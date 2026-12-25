from __future__ import annotations

import asyncio
import base64
import html
import itertools
import json
import logging
import re
from collections import OrderedDict
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from websockets.asyncio.client import connect

from .base import (
    ErrorCode,
    Handler,
    HistoricalSticker,
    IdentityScope,
    ImageTarget,
    Member,
    Mention,
    Message,
    Resource,
    SendError,
    SendResult,
)

LOGGER = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MESSAGE_CACHE_SIZE = 1024
CQ_PATTERN = re.compile(r"\[CQ:([a-zA-Z0-9_-]+)(?:,([^\]]*))?\]")


class OneBotAPIError(RuntimeError):
    pass


class OneBotAdapter:
    """NapCat 的 OneBot v11 正向 WebSocket 适配器。"""

    def __init__(
        self,
        scope: IdentityScope,
        *,
        ws_url: str,
        access_token: str = "",
    ) -> None:
        if urlparse(ws_url).scheme not in {"ws", "wss"}:
            raise ValueError("OneBot ws_url must use ws:// or wss://")
        self.scope = scope
        self.ws_url = ws_url
        self._headers = (
            {"Authorization": f"Bearer {access_token}"} if access_token else None
        )
        self._media = httpx.AsyncClient(timeout=20, follow_redirects=True)
        self._handlers: dict[str, Handler] = {}
        self._socket = None
        self._closed = asyncio.Event()
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._echoes = itertools.count(1)
        self._messages: OrderedDict[str, Message] = OrderedDict()
        self._names: OrderedDict[str, str] = OrderedDict()
        self._sent_sources: OrderedDict[str, bytes] = OrderedDict()
        self.guess_answers_with_mention = True

    def on(self, event: str, handler: Handler) -> None:
        self._handlers[event] = handler

    async def _emit(self, event: str, payload: Any) -> None:
        handler = self._handlers.get(event)
        if handler:
            await handler(payload)

    @staticmethod
    def _cache(cache: OrderedDict, key: str, value: Any) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > MESSAGE_CACHE_SIZE:
            cache.popitem(last=False)

    @staticmethod
    def _segments(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if not isinstance(value, str):
            return []
        segments: list[dict[str, Any]] = []
        offset = 0
        for match in CQ_PATTERN.finditer(value):
            if match.start() > offset:
                segments.append({"type": "text", "data": {"text": value[offset:match.start()]}})
            data = {}
            for field in (match.group(2) or "").split(","):
                key, separator, item = field.partition("=")
                if separator:
                    data[key] = html.unescape(item)
            segments.append({"type": match.group(1), "data": data})
            offset = match.end()
        if offset < len(value):
            segments.append({"type": "text", "data": {"text": value[offset:]}})
        return segments

    @staticmethod
    def _resources(segments: list[dict[str, Any]]) -> tuple[Resource, ...]:
        resources = []
        for segment in segments:
            if segment.get("type") != "image":
                continue
            data = segment.get("data") or {}
            file_key = data.get("url") or data.get("file")
            if isinstance(file_key, str) and file_key:
                resources.append(Resource("image", file_key))
        return tuple(resources)

    def _message_key(self, message_id: Any) -> str:
        return self.scope.key("message", str(message_id))

    def normalize_message(self, data: dict[str, Any]) -> Message:
        group = data.get("message_type") == "group"
        kind = "group" if group else "p2p"
        raw_user = str(data["user_id"])
        raw_chat = f"{kind}:{data['group_id'] if group else raw_user}"
        sender_id = self.scope.key("user", raw_user)
        segments = self._segments(data.get("message"))
        body = "".join(
            str((segment.get("data") or {}).get("text", ""))
            for segment in segments
            if segment.get("type") == "text"
        ).strip()
        mentions = []
        mentioned_bot = not group
        for segment in segments:
            segment_data = segment.get("data") or {}
            if segment.get("type") == "at":
                qq = str(segment_data.get("qq", ""))
                if qq == str(data.get("self_id")):
                    mentioned_bot = True
                elif qq.isdigit():
                    mentions.append(Mention(self.scope.key("user", qq)))
        reply = next(
            (
                str((segment.get("data") or {}).get("id"))
                for segment in segments
                if segment.get("type") == "reply"
                and (segment.get("data") or {}).get("id") is not None
            ),
            None,
        )
        resources = self._resources(segments)
        sender = data.get("sender") or {}
        sender_name = sender.get("card") or sender.get("nickname") or None
        message = Message(
            message_id=self._message_key(data["message_id"]),
            chat_id=self.scope.key("chat", raw_chat),
            chat_type=kind,
            sender_id=sender_id,
            sender_name=sender_name,
            sender_is_bot=raw_user == str(data.get("self_id")),
            mentioned_bot=mentioned_bot,
            body_text=body,
            content_text=body,
            raw_content_type="text" if body or not resources else "image",
            reply_to_message_id=self._message_key(reply) if reply is not None else None,
            resources=resources,
            mentions=tuple(mentions),
        )
        if sender_name:
            self._cache(self._names, sender_id, str(sender_name))
        return message

    async def _consume_events(self) -> None:
        while True:
            data = await self._queue.get()
            try:
                message = self.normalize_message(data)
                self._cache(self._messages, message.message_id, message)
                await self._emit("message", message)
            except Exception:
                LOGGER.exception(
                    "OneBot event handling failed instance=%s", self.scope.instance_id
                )
            finally:
                self._queue.task_done()

    async def _call(self, action: str, params: dict[str, Any]) -> Any:
        if self._socket is None:
            raise OneBotAPIError("OneBot is not connected")
        echo = str(next(self._echoes))
        future = asyncio.get_running_loop().create_future()
        self._pending[echo] = future
        try:
            await self._socket.send(json.dumps({
                "action": action,
                "params": params,
                "echo": echo,
            }))
            response = await asyncio.wait_for(future, timeout=20)
        finally:
            self._pending.pop(echo, None)
        if response.get("status") != "ok" or response.get("retcode", 0) != 0:
            raise OneBotAPIError(
                f"OneBot action failed action={action} retcode={response.get('retcode')}"
            )
        return response.get("data")

    def _reject_pending(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(OneBotAPIError("OneBot connection closed"))
        self._pending.clear()

    async def connect(self) -> None:
        consumer = asyncio.create_task(self._consume_events())
        delays = itertools.chain((1, 2, 4, 8, 16), itertools.repeat(30))
        try:
            while not self._closed.is_set():
                try:
                    async with connect(
                        self.ws_url,
                        additional_headers=self._headers,
                        max_size=8 * 1024 * 1024,
                        open_timeout=20,
                    ) as socket:
                        self._socket = socket
                        LOGGER.info(
                            "OneBot connected instance=%s", self.scope.instance_id
                        )
                        async for raw in socket:
                            packet = json.loads(raw)
                            echo = packet.get("echo")
                            if echo is not None:
                                future = self._pending.get(str(echo))
                                if future and not future.done():
                                    future.set_result(packet)
                            elif packet.get("post_type") == "message":
                                await self._queue.put(packet)
                except Exception:
                    if not self._closed.is_set():
                        LOGGER.warning(
                            "OneBot connection lost; reconnecting instance=%s",
                            self.scope.instance_id,
                        )
                finally:
                    self._socket = None
                    self._reject_pending()
                if not self._closed.is_set():
                    with suppress(TimeoutError):
                        await asyncio.wait_for(
                            self._closed.wait(), timeout=next(delays)
                        )
        finally:
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer

    async def close(self) -> None:
        self._closed.set()
        if self._socket:
            await self._socket.close()
        await self._media.aclose()

    async def resolve(self, user_id: str, *, fallback: str = "神秘奶友") -> str:
        raw_user = self.scope.raw("user", user_id)
        if user_id in self._names:
            return self._names[user_id]
        try:
            data = await self._call("get_stranger_info", {"user_id": int(raw_user)})
            name = str((data or {}).get("nickname") or "").strip()
            if name:
                self._cache(self._names, user_id, name)
                return name
        except Exception:
            pass
        return fallback

    async def resolve_avatar(self, user_id: str) -> str | None:
        raw_user = self.scope.raw("user", user_id)
        if not raw_user.isdigit():
            return None
        return f"https://q1.qlogo.cn/g?b=qq&nk={raw_user}&s=640"

    async def get_chat_members(self, chat_id: str) -> list[Member]:
        kind, raw_id = self.scope.raw("chat", chat_id).split(":", 1)
        if kind != "group":
            return []
        rows = await self._call(
            "get_group_member_list",
            {"group_id": int(raw_id), "no_cache": False},
        )
        return [
            Member(
                self.scope.key("user", str(row["user_id"])),
                row.get("card") or row.get("nickname") or None,
            )
            for row in (rows or [])
            if str(row.get("user_id", "")).isdigit()
        ]

    async def get_recent_stickers(self, chat_id: str) -> list[HistoricalSticker]:
        return []

    async def resolve_image_target(self, message: Message) -> ImageTarget:
        if message.resources:
            resource = message.resources[0]
            return ImageTarget(message.message_id, resource.file_key, "image", "resolved")
        if not message.reply_to_message_id:
            return ImageTarget()
        parent = self._messages.get(message.reply_to_message_id)
        if parent and parent.resources:
            resource = parent.resources[0]
            return ImageTarget(parent.message_id, resource.file_key, "image", "resolved")
        try:
            raw_id = self.scope.raw("message", message.reply_to_message_id)
            data = await self._call("get_msg", {"message_id": int(raw_id)})
            resources = self._resources(self._segments((data or {}).get("message")))
            if resources:
                return ImageTarget(
                    message.reply_to_message_id,
                    resources[0].file_key,
                    "image",
                    "resolved",
                )
        except Exception:
            return ImageTarget(reason="quote_unavailable")
        return ImageTarget(reason="not_image")

    async def download_target(self, target: ImageTarget) -> bytes | None:
        if target.file_key in self._sent_sources:
            return self._sent_sources[target.file_key]
        if not target.file_key:
            return None
        source = target.file_key
        if urlparse(source).scheme not in {"http", "https"}:
            try:
                data = await self._call("get_image", {"file": source})
                source = str((data or {}).get("url") or (data or {}).get("file") or "")
            except Exception:
                return None
        path = Path(source)
        if path.is_file():
            data = await asyncio.to_thread(path.read_bytes)
            return data if len(data) <= MAX_IMAGE_BYTES else None
        if urlparse(source).scheme not in {"http", "https"}:
            return None
        try:
            async with self._media.stream("GET", source) as response:
                response.raise_for_status()
                result = bytearray()
                async for chunk in response.aiter_bytes():
                    result.extend(chunk)
                    if len(result) > MAX_IMAGE_BYTES:
                        return None
                return bytes(result)
        except httpx.HTTPError:
            return None

    @staticmethod
    def _source_bytes(source: bytes | str | Path) -> bytes:
        return source if isinstance(source, bytes) else Path(source).read_bytes()

    @classmethod
    def _media_segment(cls, kind: str, source: bytes | str | Path) -> dict[str, Any]:
        data = cls._source_bytes(source)
        return {
            "type": kind,
            "data": {"file": "base64://" + base64.b64encode(data).decode()},
        }

    async def send(
        self,
        chat_id: str,
        content: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> SendResult:
        try:
            kind, raw_id = self.scope.raw("chat", chat_id).split(":", 1)
            segments = []
            reply_to = (options or {}).get("reply_to")
            if reply_to:
                segments.append({
                    "type": "reply",
                    "data": {"id": self.scope.raw("message", reply_to)},
                })
            text = str(
                content.get("text")
                or content.get("fallback_text")
                or content.get("caption")
                or ""
            )
            if text:
                segments.append({"type": "text", "data": {"text": text}})
            sent_source = None
            if "gallery" in content:
                for item in content["gallery"]:
                    source = item.get("source")
                    if source is not None:
                        sent_source = sent_source or self._source_bytes(source)
                        segments.append(self._media_segment("image", source))
            elif "image" in content:
                source = content["image"]["source"]
                sent_source = self._source_bytes(source)
                segments.append(self._media_segment("image", source))
            elif "audio" in content:
                segments.append(self._media_segment("record", content["audio"]["source"]))
            if not segments or (reply_to and len(segments) == 1):
                raise OneBotAPIError("OneBot needs text or media")
            action = "send_group_msg" if kind == "group" else "send_private_msg"
            id_key = "group_id" if kind == "group" else "user_id"
            data = await self._call(action, {
                id_key: int(raw_id),
                "message": segments,
            })
            message_id = self._message_key((data or {})["message_id"])
            resources = ()
            if sent_source is not None:
                self._cache(self._sent_sources, message_id, sent_source)
                resources = (Resource("image", message_id),)
            self._cache(self._messages, message_id, Message(
                message_id=message_id,
                chat_id=chat_id,
                chat_type=kind,
                sender_id=self.scope.key("user", "bot"),
                sender_is_bot=True,
                body_text=text,
                content_text=text,
                resources=resources,
            ))
            return SendResult(True, message_id=message_id)
        except TimeoutError:
            return SendResult(False, error=SendError(ErrorCode.SEND_TIMEOUT))
        except Exception as error:
            LOGGER.warning(
                "OneBot send failed instance=%s", self.scope.instance_id
            )
            return SendResult(False, error=SendError(ErrorCode.UNKNOWN, str(error)))

    async def update_card(
        self, message_id: str, card: dict[str, Any]
    ) -> SendResult:
        return SendResult(False, error=SendError(ErrorCode.NOT_SUPPORTED))

    def catalog_document(self, document_id: str, section_block_id: str):
        raise NotImplementedError("OneBot has no Feishu catalog document")
