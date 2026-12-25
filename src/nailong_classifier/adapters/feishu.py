from __future__ import annotations

import asyncio
import io
import json
import logging
import time
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from lark_channel import FeishuChannel, PolicyConfig, SecurityConfig
from lark_channel.channel.config import ChatQueueConfig, SafetyConfig, TextBatchConfig
from lark_channel.channel.types import MediaSource, ReplyRef
from lark_channel.core import LogLevel

from ..integrations.catalog_document import CatalogDocumentClient
from ..integrations.contest_document import ContestDocumentClient
from ..integrations.contact import ContactResolver
from .base import (
    CardAction,
    Handler,
    HistoricalSticker,
    IdentityScope,
    ImageTarget,
    Member,
    MembersAdded,
    Mention,
    Message,
    Resource,
    SendError,
    SendResult,
)

LOGGER = logging.getLogger(__name__)


def _decode_message_content(raw: dict[str, Any]) -> Any:
    body = raw.get("body")
    content = body.get("content") if isinstance(body, dict) else raw.get("content")
    if isinstance(content, str):
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {}
    return content or {}


def _find_key(value: Any, key: str) -> str | None:
    if isinstance(value, dict):
        result = value.get(key)
        if isinstance(result, str) and result:
            return result
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return None
    for nested in children:
        found = _find_key(nested, key)
        if found:
            return found
    return None


def _find_image_key(value: Any) -> str | None:
    return _find_key(value, "image_key")


def _find_file_key(value: Any) -> str | None:
    return _find_key(value, "file_key")


def _analysis_url(file_key: str | None) -> str | None:
    if not file_key:
        return None
    return f"https://s3-imfile.feishucdn.com/static-resource/v1/{file_key}~"


def _raw_parent_id(message) -> str | None:
    raw = getattr(message, "raw", None)
    if not isinstance(raw, dict):
        return None
    nested = raw.get("message")
    parent_id = nested.get("parent_id") if isinstance(nested, dict) else None
    parent_id = parent_id or raw.get("parent_id")
    return parent_id if isinstance(parent_id, str) and parent_id else None


class FeishuAdapter:
    """将飞书 SDK 事件、媒体与返回值转换为统一协议。"""

    def __init__(
        self,
        scope: IdentityScope,
        *,
        app_id: str,
        app_secret: str = "",
        gateway_url: str = "",
        gateway_token: str = "",
    ) -> None:
        self.scope = scope
        self._app_id = app_id
        self._gateway_url = gateway_url.strip().rstrip("/")
        self._gateway_token = gateway_token.strip()
        self._gateway_seq = 0
        self._gateway_stopping = asyncio.Event()
        self._gateway_task: asyncio.Task[None] | None = None

        channel_kwargs: dict[str, Any] = {
            "app_id": app_id,
            "app_secret": self._gateway_token if self._gateway_url else app_secret,
            "log_level": LogLevel.ERROR,
            "policy": PolicyConfig(dm_policy="open", group_policy="open", require_mention=False),
            # 群聊高并发下禁止 SDK 合并多条消息，按群严格串行投递，防止不同群友消息串在一起。
            "safety": SafetyConfig(
                text_batch=TextBatchConfig(delay_ms=0),
                chat_queue=ChatQueueConfig(enabled=True, merge_while_busy=False),
            ),
            "security": SecurityConfig(mode="audit"),
        }
        if self._gateway_url:
            channel_kwargs["domain"] = self._gateway_url
            channel_kwargs["transport"] = "webhook"
        self.channel = FeishuChannel(**channel_kwargs)
        self.contacts = ContactResolver(self.channel.client)
        self._user_chats: dict[str, str] = {}
        self._member_cache: dict[str, tuple[float, tuple[Member, ...]]] = {}
        self._member_lock = asyncio.Lock()
        self._card_image_keys: dict[str, str] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def normalize_message(self, message) -> Message:
        # 平台事件里真实的 @ 显示名也可用于之后查询这个人，不从正文猜昵称。
        self.contacts.remember(message.sender_id, message.sender_name)
        if message.chat_type == "group" and message.sender_id:
            self._user_chats[message.sender_id] = message.chat_id
        for item in getattr(message, "mentions", ()):
            if item.open_id and not item.is_bot:
                self.contacts.remember(item.open_id, item.name)
                if message.chat_type == "group":
                    self._user_chats[item.open_id] = message.chat_id
        parent = message.reply_to_message_id or _raw_parent_id(message)
        return Message(
            message_id=self.scope.key("message", message.message_id),
            chat_id=self.scope.key("chat", message.chat_id),
            chat_type=message.chat_type,
            sender_id=self.scope.key("user", message.sender_id),
            sender_name=message.sender_name or self.contacts.cached_name(message.sender_id),
            sender_is_bot=message.sender_is_bot,
            mentioned_bot=message.mentioned_bot,
            body_text=message.body_text or "",
            content_text=message.content_text or "",
            raw_content_type=message.raw_content_type,
            reply_to_message_id=self.scope.key("message", parent) if parent else None,
            resources=tuple(Resource(item.type, item.file_key) for item in message.resources),
            mentions=tuple(
                Mention(self.scope.key("user", item.open_id), item.name, item.is_bot)
                for item in getattr(message, "mentions", ())
                if item.open_id
            ),
            native=message,
        )

    def on(self, event: str, handler: Handler) -> None:
        async def forward(native) -> None:
            if event == "message":
                batched = getattr(native, "batched_sources", None)
                items = list(batched) if isinstance(batched, list) and len(batched) > 1 else [native]
                payloads = [self.normalize_message(item) for item in items]
            elif event == "members_added":
                payload = self.normalize_members_added(native)
                if payload is None:
                    return
                payloads = [payload]
            elif event == "card_action":
                chat_id = getattr(native, "chat_id", "")
                operator_id = getattr(getattr(native, "operator", None), "open_id", "")
                form_value = getattr(native.action, "form_value", None)
                payloads = [CardAction(
                    self.scope.key("message", native.message_id),
                    native.action.value,
                    native.action.tag,
                    chat_id=self.scope.key("chat", chat_id) if chat_id else "",
                    operator_id=self.scope.key("user", operator_id) if operator_id else "",
                    form_value=form_value if isinstance(form_value, dict) else {},
                )]
            else:
                payloads = [native]
            # SDK 在自己的后台线程/事件循环中派发。把业务统一转回运行循环，
            # 才能让多个飞书实例、QQ 和定时任务安全共用 asyncio 锁。
            if self._loop is None:
                raise RuntimeError("Adapter has not connected")
            for payload in payloads:
                if asyncio.get_running_loop() is self._loop:
                    await handler(payload)
                else:
                    await asyncio.wrap_future(
                        asyncio.run_coroutine_threadsafe(handler(payload), self._loop)
                    )

        if event == "members_added":
            self.channel.on_raw_event("im.chat.member.user.added_v1", forward)
            LOGGER.info(
                "Feishu member event handler registered instance=%s",
                self.scope.instance_id,
            )
        else:
            self.channel.on(
                "cardAction" if event == "card_action" else event, forward
            )

    def normalize_members_added(self, native: Any) -> MembersAdded | None:
        """兼容嵌套 UserID 与旧扁平事件；昵称缺失留给业务按身份反查。

        入群事件先记录接收与结构，再解析，避免空名单被静默吞掉。诊断日志
        只记字段名和人数，不输出原始事件、群 ID 或成员姓名。
        """
        data = native.get("event", native) if isinstance(native, dict) else None
        LOGGER.info(
            "Feishu member event received instance=%s fields=%s",
            self.scope.instance_id,
            sorted(data) if isinstance(data, dict) else [],
        )
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("chat_id"), str)
            or not data["chat_id"]
            or not isinstance(data.get("users"), list)
        ):
            LOGGER.warning(
                "Invalid Feishu member event structure instance=%s",
                self.scope.instance_id,
            )
            return None
        members = []
        seen: set[str] = set()
        for user in data["users"]:
            if not isinstance(user, dict):
                continue
            user_id = user.get("open_id")
            if not isinstance(user_id, str) or not user_id:
                identity = user.get("user_id")
                # UserID 内的 user_id/union_id 与 open_id 不是同一种身份；
                # 必须取 open_id，才能与消息、通讯录和欢迎去重的身份保持一致。
                user_id = identity.get("open_id") if isinstance(identity, dict) else identity
            if not isinstance(user_id, str) or not user_id or user_id in seen:
                continue
            seen.add(user_id)
            real_name = user.get("name")
            real_name = real_name.strip() if isinstance(real_name, str) else None
            name = user.get("nickname") or real_name
            name = name.strip() if isinstance(name, str) else None
            self._user_chats[user_id] = data["chat_id"]
            self.contacts.remember(user_id, name)
            members.append(Member(self.scope.key("user", user_id), name or None, real_name or None))
        LOGGER.info(
            "Feishu member event normalized instance=%s received=%d members=%d missing_names=%d",
            self.scope.instance_id,
            len(data["users"]),
            len(members),
            sum(member.name is None for member in members),
        )
        operator = data.get("operator_id")
        operator_id = operator.get("open_id") if isinstance(operator, dict) else None
        scoped_operator_id = None
        if isinstance(operator_id, str) and operator_id.startswith("ou_") and len(operator_id) > 3:
            self._user_chats[operator_id] = data["chat_id"]
            scoped_operator_id = self.scope.key("user", operator_id)
        return MembersAdded(
            self.scope.key("chat", data["chat_id"]), tuple(members), scoped_operator_id
        )

    async def connect(self) -> None:
        self._loop = asyncio.get_running_loop()
        await self.channel.connect()
        if self._gateway_url and self._gateway_task is None:
            self._gateway_stopping.clear()
            self._gateway_task = asyncio.create_task(
                self._consume_gateway_events(),
                name=f"feishu-gateway-{self.scope.instance_id}",
            )

    async def _consume_gateway_events(self) -> None:
        """从共享无密钥网关消费 NDJSON 事件流并喂给 FeishuChannel 原生分发器。"""
        backoff = 2.0
        startup_synced = False
        startup_floor_seq = 0
        stream_url = f"{self._gateway_url}/v1/bots/{self._app_id}/events/stream"
        headers = {"X-Gateway-Token": self._gateway_token, "Accept": "application/x-ndjson"}
        timeout = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            while not self._gateway_stopping.is_set():
                reconnect_immediately = False
                try:
                    params = {"after_seq": str(self._gateway_seq)}
                    async with client.stream("GET", stream_url, params=params, headers=headers) as resp:
                        if resp.status_code != 200:
                            body = (await resp.aread())[:200].decode("utf-8", errors="replace")
                            raise RuntimeError(f"gateway stream HTTP {resp.status_code}: {body}")
                        backoff = 2.0
                        async for line in resp.aiter_lines():
                            if self._gateway_stopping.is_set():
                                break
                            line = line.strip()
                            if not line:
                                continue
                            frame = json.loads(line)
                            ftype = frame.get("type")
                            if ftype == "hello":
                                latest_seq = int(frame.get("latest_seq") or 0)
                                effective_after = frame.get("effective_after_seq")
                                if not startup_synced:
                                    startup_synced = True
                                    if self._gateway_seq == 0 and latest_seq > 0:
                                        startup_floor_seq = latest_seq
                                        self._gateway_seq = latest_seq
                                        LOGGER.info(
                                            "Feishu gateway startup fast-forward instance=%s skip_until_seq=%d",
                                            self.scope.instance_id,
                                            startup_floor_seq,
                                        )
                                        continue
                                if effective_after is None and self._gateway_seq > latest_seq:
                                    LOGGER.info(
                                        "Feishu gateway epoch reset detected instance=%s old_seq=%d server_latest=%d; resetting cursor to 0",
                                        self.scope.instance_id,
                                        self._gateway_seq,
                                        latest_seq,
                                    )
                                    self._gateway_seq = 0
                                    startup_floor_seq = 0
                                    reconnect_immediately = True
                                    break
                                if effective_after is not None and int(effective_after) < self._gateway_seq:
                                    self._gateway_seq = int(effective_after)
                                continue
                            if ftype != "event":
                                continue
                            seq = int(frame.get("seq") or 0)
                            if seq > 0 and seq <= startup_floor_seq:
                                continue
                            raw = frame.get("raw")
                            if isinstance(raw, dict):
                                raw_bytes = json.dumps(raw, ensure_ascii=False).encode("utf-8")
                                status_code, resp_body = await self.channel.handle_webhook_request({}, raw_bytes)
                                if status_code >= 400:
                                    LOGGER.warning(
                                        "Feishu gateway event rejected by SDK instance=%s seq=%s status=%d body=%s",
                                        self.scope.instance_id,
                                        frame.get("seq"),
                                        status_code,
                                        resp_body[:200].decode("utf-8", errors="replace"),
                                    )
                            if seq > 0:
                                self._gateway_seq = seq
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if not self._gateway_stopping.is_set():
                        LOGGER.warning(
                            "Feishu gateway stream disconnected instance=%s seq=%d retry=%.0fs: %s",
                            self.scope.instance_id,
                            self._gateway_seq,
                            backoff,
                            str(exc)[:200],
                        )
                        with suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(self._gateway_stopping.wait(), timeout=backoff)
                        backoff = min(30.0, backoff * 2)
                if reconnect_immediately:
                    continue

    async def close(self) -> None:
        self._gateway_stopping.set()
        if self._gateway_task is not None:
            self._gateway_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._gateway_task
            self._gateway_task = None
        await self.channel.disconnect()

    async def resolve(self, user_id: str, *, fallback: str = "神秘奶友") -> str:
        raw_id = self.scope.raw("user", user_id)
        try:
            name = await asyncio.wait_for(self.contacts.resolve(raw_id, fallback=""), timeout=3)
        except Exception:
            name = self.contacts.cached_name(raw_id)
        if name:
            return name
        chat_id = self._user_chats.get(raw_id)
        if chat_id:
            try:
                await self.get_chat_members(self.scope.key("chat", chat_id))
            except Exception:
                # 群成员权限也不可用时不阻断起名，且失败缓存避免每次求名重复请求。
                LOGGER.warning("Feishu member name fallback unavailable instance=%s",
                               self.scope.instance_id)
        return self.contacts.cached_name(raw_id) or fallback

    async def resolve_avatar(self, user_id: str) -> str | None:
        return await self.contacts.resolve_avatar(self.scope.raw("user", user_id))

    async def resolve_real_name(self, user_id: str) -> str | None:
        try:
            return await asyncio.wait_for(
                self.contacts.resolve_real_name(self.scope.raw("user", user_id)), timeout=3,
            )
        except TimeoutError:
            return None

    async def get_chat_members(self, chat_id: str) -> list[Member]:
        raw_chat = self.scope.raw("chat", chat_id)
        async with self._member_lock:
            cached = self._member_cache.get(raw_chat)
            if cached and time.monotonic() < cached[0]:
                return list(cached[1])
            try:
                members = await asyncio.wait_for(
                    self.channel.get_chat_members(
                        raw_chat, page_size=100, max_pages=100, force=True
                    ),
                    timeout=5,
                )
            except Exception:
                self._member_cache[raw_chat] = (time.monotonic() + 60, ())
                raise
            normalized = []
            for member in members:
                self.contacts.remember(member.id, member.name)
                self._user_chats[member.id] = raw_chat
                normalized.append(Member(self.scope.key("user", member.id), member.name))
            self._member_cache[raw_chat] = (time.monotonic() + 300, tuple(normalized))
            return normalized

    async def get_recent_stickers(self, chat_id: str) -> list[HistoricalSticker]:
        raw_chat = self.scope.raw("chat", chat_id)
        stickers: list[HistoricalSticker] = []
        page_token = ""
        scanned = 0
        while scanned < 500 and len(stickers) < 100:
            queries = [
                ("container_id_type", "chat"),
                ("container_id", raw_chat),
                ("sort_type", "ByCreateTimeDesc"),
                ("page_size", "50"),
            ]
            if page_token:
                queries.append(("page_token", page_token))
            data = await self.channel._raw_tenant_get(
                "/open-apis/im/v1/messages", {}, queries,
            )
            items = data.get("items") or []
            scanned += len(items)
            for item in items:
                if not isinstance(item, dict) or item.get("msg_type") != "sticker":
                    continue
                body = item.get("body")
                content = body.get("content") if isinstance(body, dict) else ""
                try:
                    content = json.loads(content) if isinstance(content, str) else content
                except json.JSONDecodeError:
                    continue
                file_key = _find_file_key(content)
                sender = item.get("sender")
                sender_id = sender.get("id") if isinstance(sender, dict) else None
                message_id = item.get("message_id")
                if all(isinstance(value, str) and value for value in (
                    file_key, sender_id, message_id,
                )):
                    stickers.append(HistoricalSticker(
                        self.scope.key("message", message_id),
                        file_key,
                        self.scope.key("user", sender_id),
                    ))
            page_token = data.get("page_token") or ""
            if not data.get("has_more") or not page_token:
                break
        return stickers

    async def resolve_image_target(self, message: Message) -> ImageTarget:
        for kind in ("image", "sticker"):
            resource = next((r for r in message.resources if r.type == kind), None)
            if resource:
                return ImageTarget(
                    message.message_id,
                    resource.file_key,
                    kind,
                    "resolved",
                    _analysis_url(resource.file_key),
                )
        if not message.reply_to_message_id:
            return ImageTarget()
        native = message.native
        if native is None:
            return ImageTarget(reason="quote_unavailable")
        if not native.reply_to_message_id:
            native = replace(
                native,
                reply=ReplyRef(
                    message_id=self.scope.raw("message", message.reply_to_message_id)
                ),
            )
        resolutions = await self.channel.resolve_quoted_contexts(
            [native], chat_mode=message.chat_type
        )
        resolution = resolutions.get(native.message_id)
        if not resolution or resolution.decision != "resolved" or not resolution.context:
            return ImageTarget(reason="quote_unavailable")
        context = resolution.context
        kind = "sticker" if context.content_type == "sticker" else "image"
        body = _decode_message_content(context.raw)
        key = _find_file_key(body) if kind == "sticker" else _find_image_key(body)
        return ImageTarget(
            self.scope.key("message", context.message_id),
            key,
            kind,
            "resolved" if key else "quoted_message_has_no_image",
            _analysis_url(key),
        )

    async def resolve_quoted_message(self, message: Message) -> dict[str, Any] | None:
        """解析被回复的文本/富文本消息（供「入典」等功能提取原话与当事人）。"""
        parent_id = message.reply_to_message_id
        if not parent_id:
            return None
        raw_message_id = self.scope.raw("message", parent_id)

        def _extract_text(payload: Any) -> str:
            if isinstance(payload, dict):
                if isinstance(payload.get("text"), str) and payload["text"].strip():
                    return payload["text"].strip()
                parts: list[str] = []
                title = payload.get("title")
                if isinstance(title, str) and title.strip():
                    parts.append(title.strip())
                content = payload.get("content")
                if isinstance(content, list):
                    for line in content:
                        if isinstance(line, list):
                            line_parts = [
                                str(node.get("text", "")).strip()
                                for node in line
                                if isinstance(node, dict) and node.get("tag") in {"text", "a"}
                            ]
                            joined = "".join(line_parts).strip()
                            if joined:
                                parts.append(joined)
                return "\n".join(parts).strip()
            return ""

        native = message.native
        if native is not None:
            if not native.reply_to_message_id:
                native = replace(native, reply=ReplyRef(message_id=raw_message_id))
            try:
                resolutions = await self.channel.resolve_quoted_contexts(
                    [native], chat_mode=message.chat_type
                )
                resolution = resolutions.get(native.message_id)
                if resolution and resolution.decision == "resolved" and resolution.context:
                    ctx = resolution.context
                    raw = ctx.raw if isinstance(ctx.raw, dict) else {}
                    decoded = _decode_message_content(raw)
                    text = _extract_text(decoded)
                    sender = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}
                    raw_sender_id = (
                        sender.get("id")
                        or getattr(ctx, "sender_id", None)
                        or ""
                    )
                    if text:
                        return {
                            "message_id": self.scope.key("message", ctx.message_id),
                            "sender_id": (
                                self.scope.key("user", str(raw_sender_id))
                                if raw_sender_id
                                else ""
                            ),
                            "text": text,
                            "content_type": str(ctx.content_type or "text"),
                        }
            except Exception:
                LOGGER.warning("Quoted context text resolve failed; falling back to tenant GET")

        try:
            data = await self.channel._raw_tenant_get(
                f"/open-apis/im/v1/messages/{raw_message_id}", {}, [],
            )
            items = data.get("items") or []
            item = items[0] if items and isinstance(items[0], dict) else None
            if item is None:
                return None
            decoded = _decode_message_content(item)
            text = _extract_text(decoded)
            sender = item.get("sender") if isinstance(item.get("sender"), dict) else {}
            raw_sender_id = sender.get("id") or ""
            if not text:
                return None
            return {
                "message_id": parent_id,
                "sender_id": self.scope.key("user", str(raw_sender_id)) if raw_sender_id else "",
                "text": text,
                "content_type": str(item.get("msg_type") or "text"),
            }
        except Exception:
            LOGGER.warning("Failed to fetch quoted message text message_id=%s", raw_message_id)
            return None

    async def recover_image_target(self, message_id: str) -> ImageTarget:
        raw_message_id = self.scope.raw("message", message_id)
        data = await self.channel._raw_tenant_get(
            f"/open-apis/im/v1/messages/{raw_message_id}", {}, [],
        )
        items = data.get("items") or []
        item = items[0] if items and isinstance(items[0], dict) else None
        if item is None:
            return ImageTarget(message_id=message_id, reason="message_unavailable")
        message_type = item.get("msg_type")
        if message_type not in {"image", "sticker"}:
            return ImageTarget(message_id=message_id, reason="not_image")
        body = item.get("body")
        content = body.get("content") if isinstance(body, dict) else ""
        try:
            content = json.loads(content) if isinstance(content, str) else content
        except json.JSONDecodeError:
            content = {}
        key = _find_file_key(content) if message_type == "sticker" else _find_image_key(content)
        return ImageTarget(
            message_id,
            key,
            message_type,
            "resolved" if key else "message_has_no_image",
            _analysis_url(key),
        )

    async def download_target(self, target: ImageTarget) -> bytes | None:
        if not target.file_key:
            return None
        message_id = (
            self.scope.raw("message", target.message_id) if target.message_id else None
        )
        attempts: list[tuple[str | None, str]] = [(message_id, "image")]
        if target.resource_type == "sticker":
            attempts.extend([(message_id, "file"), (None, "image"), (None, "file")])
        else:
            # 引用机器人发出的富文本/卡片图片时，部分资源需回退到独立图片或文件接口下载。
            attempts.extend([(None, "image"), (message_id, "file"), (None, "file")])
        for source_id, kind in attempts:
            content = await self.channel.download_resource(
                target.file_key, resource_type=kind, message_id=source_id
            )
            if content:
                return content
        return None

    def _result(self, result) -> SendResult:
        error = (
            SendError(
                getattr(result.error.code, "value", str(result.error.code)),
                str(getattr(result.error, "message", "")),
            )
            if result.error
            else None
        )
        return SendResult(
            result.success,
            self.scope.key("message", result.message_id) if result.message_id else None,
            error,
        )

    async def _card_with_banner(
        self,
        card: dict[str, Any],
        card_banner: dict[str, Any],
    ) -> dict[str, Any]:
        source = card_banner.get("source")
        cache_key = card_banner.get("cache_key")
        if (
            not isinstance(card.get("body"), dict)
            or not isinstance(cache_key, str)
            or not cache_key
        ):
            raise ValueError("invalid_card_banner")
        if isinstance(source, bytes):
            media = MediaSource(kind="buffer", buffer=source)
        elif isinstance(source, (str, Path)):
            media = MediaSource(kind="file", path=str(source))
        elif isinstance(source, MediaSource):
            media = source
        else:
            raise ValueError("invalid_card_banner")
        key = self._card_image_keys.get(cache_key)
        if key is None:
            key = await self.channel.upload_media(media, kind="image")
            if not key:
                raise ValueError("upload_failed")
            self._card_image_keys[cache_key] = key
        result = dict(card)
        body = dict(result["body"])
        elements = list(body.get("elements") or ())
        banner_el: dict[str, Any] = {
            "tag": "img",
            "img_key": key,
            "scale_type": "fit_horizontal",
            "preview": bool(card_banner.get("preview", False)),
            "alt": {
                "tag": "plain_text",
                "content": card_banner.get("alt", "横幅插画"),
            },
        }
        for opt_key in ("corner_radius", "margin", "transparent"):
            if opt_key in card_banner:
                banner_el[opt_key] = card_banner[opt_key]
        elements.insert(0, banner_el)
        body["elements"] = elements
        result["body"] = body
        return result

    async def image_url_for_analysis(self, image_bytes: bytes) -> str | None:
        key = await self.channel.upload_media(
            MediaSource(kind="buffer", buffer=image_bytes),
            kind="image",
        )
        if not key:
            return None
        return f"https://s3-imfile.feishucdn.com/static-resource/v1/{key}~"

    async def send(
        self, chat_id: str, content: dict[str, Any], options: dict[str, Any] | None = None
    ) -> SendResult:
        payload = {key: value for key, value in content.items() if key != "fallback_text"}
        card_banner = payload.pop("card_banner", None)
        if isinstance(card_banner, dict):
            card = payload.get("card")
            if not isinstance(card, dict):
                return SendResult(False, error=SendError("invalid_card_banner"))
            try:
                payload["card"] = await self._card_with_banner(card, card_banner)
            except Exception:
                LOGGER.exception("Failed to prepare card banner")
                return SendResult(False, error=SendError("upload_failed"))
        image = payload.get("image")
        if isinstance(image, dict) and image.get("presentation") == "card":
            source = image.get("source")
            if isinstance(source, bytes):
                media = MediaSource(kind="buffer", buffer=source)
            elif isinstance(source, (str, Path)):
                media = MediaSource(kind="file", path=str(source))
            elif isinstance(source, MediaSource):
                media = source
            else:
                return SendResult(False, error=SendError("invalid_image"))
            try:
                key = await self.channel.upload_media(media, kind="image")
                if not key:
                    return SendResult(False, error=SendError("upload_failed"))
            except Exception:
                LOGGER.exception("Failed to upload card image")
                return SendResult(False, error=SendError("upload_failed"))
            # 调用方显式选择图片卡片；只包装上传结果，不在接入层判断图片业务或格式。
            elements = [{
                "tag": "img", "img_key": key,
                "alt": {"tag": "plain_text", "content": image.get("alt", "图片")},
                "scale_type": "fit_horizontal", "preview": True,
            }]
            if payload.get("caption"):
                elements.append({"tag": "markdown", "content": payload["caption"]})
            payload = {"card": {
                "schema": "2.0", "config": {"width_mode": "default"},
                "body": {"elements": elements},
            }}
        audio = payload.get("audio")
        if isinstance(audio, dict) and "duration_ms" in audio:
            duration, source = audio["duration_ms"], audio.get("source")
            if (
                type(duration) is not int
                or not 0 < duration <= 90500
                or not isinstance(source, bytes)
            ):
                return SendResult(False, error=SendError("invalid_audio"))
            # SDK 的普通 audio 上传没有透传 duration，飞书会把可播放语音显示成 00:00。
            # 在飞书边界显式上传毫秒时长，再复用 SDK 的消息发送和引用消息处理。
            from lark_channel.api.im.v1.model.create_file_request import CreateFileRequest
            from lark_channel.api.im.v1.model.create_file_request_body import CreateFileRequestBody

            try:
                with io.BytesIO(source) as stream:
                    stream.name = "nailong.opus"
                    body = (
                        CreateFileRequestBody.builder()
                        .file_type("opus")
                        .file_name(stream.name)
                        .duration(duration)
                        .file(stream)
                        .build()
                    )
                    response = await self.channel.client.im.v1.file.acreate(
                        CreateFileRequest.builder().request_body(body).build()
                    )
                key = response.data.file_key if response.code == 0 and response.data else None
                if not key:
                    LOGGER.warning("Audio upload rejected code=%s", response.code)
                    return SendResult(False, error=SendError("upload_failed"))
            except Exception:
                LOGGER.exception("Failed to upload audio with duration")
                return SendResult(False, error=SendError("upload_failed"))
            payload["audio"] = {"source": MediaSource(kind="key", key=key)}
        if "gallery" in payload:
            rows = [[{"tag": "text", "text": payload.get("caption", "")}]]
            for item in payload["gallery"]:
                try:
                    key = await self.channel.upload_media(
                        MediaSource(kind="file", path=str(item["source"])), kind="image"
                    )
                except Exception:
                    LOGGER.exception("Failed to upload gallery image")
                    continue
                rows.extend([
                    [{"tag": "img", "image_key": key}],
                    [{"tag": "text", "text": item["caption"]}],
                ])
            if len(rows) == 1:
                return SendResult(False, error=SendError("upload_failed"))
            payload = {"post": {"zh_cn": {"title": "奶龙图鉴", "content": rows}}}
        native_options = dict(options or {})
        raw_chat_id = self.scope.raw("chat", chat_id)
        if native_options.get("reply_to"):
            native_options["reply_to"] = self.scope.raw(
                "message", native_options["reply_to"]
            )
        return self._result(
            await self.channel.send(
                raw_chat_id, payload, native_options or None
            )
        )

    async def update_card(self, message_id: str, card: dict[str, Any]) -> SendResult:
        card_banner = card.get("card_banner")
        if isinstance(card_banner, dict) and isinstance(card.get("card"), dict):
            try:
                card = await self._card_with_banner(card["card"], card_banner)
            except Exception:
                LOGGER.exception("Failed to prepare updated card banner")
                return SendResult(False, error=SendError("upload_failed"))
        return self._result(
            await self.channel.update_card(self.scope.raw("message", message_id), card)
        )

    async def upload_card_image(
        self,
        source: str | Path | bytes,
        *,
        cache_key: str | None = None,
    ) -> str | None:
        """上传卡片内嵌图片（如奶家族角色立绘），支持按 cache_key 复用。"""
        if cache_key and cache_key in self._card_image_keys:
            return self._card_image_keys[cache_key]
        if isinstance(source, bytes):
            media = MediaSource(kind="buffer", buffer=source)
        elif isinstance(source, (str, Path)):
            media = MediaSource(kind="file", path=str(source))
        else:
            return None
        try:
            key = await self.channel.upload_media(media, kind="image")
        except Exception:
            LOGGER.exception("Failed to upload inline card image")
            return None
        if key and cache_key:
            self._card_image_keys[cache_key] = key
        return key

    async def send_to_user(
        self,
        user_open_id: str,
        content: dict[str, Any],
    ) -> SendResult:
        """按 open_id 直接私聊发送飞书卡片或文本，不打扰群聊。"""
        raw_open_id = self.scope.raw("user", user_open_id)
        if not raw_open_id:
            return SendResult(False, error=SendError("invalid_open_id"))
        payload = {key: value for key, value in content.items() if key != "fallback_text"}
        card_banner = payload.pop("card_banner", None)
        if isinstance(card_banner, dict):
            card = payload.get("card")
            if not isinstance(card, dict):
                return SendResult(False, error=SendError("invalid_card_banner"))
            try:
                payload["card"] = await self._card_with_banner(card, card_banner)
            except Exception:
                LOGGER.exception("Failed to prepare DM card banner")
                return SendResult(False, error=SendError("upload_failed"))

        from lark_channel.api.im.v1.model.create_message_request import CreateMessageRequest
        from lark_channel.api.im.v1.model.create_message_request_body import CreateMessageRequestBody

        if isinstance(payload.get("card"), dict):
            msg_type = "interactive"
            body_content = json.dumps(payload["card"], ensure_ascii=False)
        elif isinstance(payload.get("text"), str):
            msg_type = "text"
            body_content = json.dumps({"text": payload["text"]}, ensure_ascii=False)
        else:
            return SendResult(False, error=SendError("unsupported_dm_payload"))

        try:
            request = (
                CreateMessageRequest.builder()
                .receive_id_type("open_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(raw_open_id)
                    .msg_type(msg_type)
                    .content(body_content)
                    .build()
                )
                .build()
            )
            response = await self.channel.client.im.v1.message.acreate(request)
            if getattr(response, "code", -1) != 0:
                return SendResult(
                    False,
                    error=SendError(
                        str(getattr(response, "code", "unknown")),
                        str(getattr(response, "msg", "")),
                    ),
                )
            msg_id = getattr(getattr(response, "data", None), "message_id", None)
            return SendResult(
                True,
                self.scope.key("message", msg_id) if msg_id else None,
            )
        except Exception as error:
            LOGGER.exception("Failed to send direct message to open_id=%s", raw_open_id)
            return SendResult(False, error=SendError("dm_failed", str(error)))

    def catalog_document(self, document_id: str, section_block_id: str):
        return CatalogDocumentClient(
            self.channel.client,
            document_id=document_id,
            section_block_id=section_block_id,
        )

    def _contest_document(self) -> ContestDocumentClient:
        client = getattr(self, "_contest_document_client", None)
        if client is None:
            client = ContestDocumentClient(self.channel.client)
            self._contest_document_client = client
        return client

    async def count_contest_submissions(self, wiki_tokens: tuple[str, ...]) -> dict[str, int]:
        return await self._contest_document().count_entries(wiki_tokens)

    async def list_contest_submissions(self, wiki_tokens: tuple[str, ...]):
        return await self._contest_document().list_entries(wiki_tokens)

    async def contest_image_keys(
        self, document_id: str, anchor: str, tokens: tuple[str, ...],
    ) -> tuple[str, ...]:
        document = self.catalog_document(document_id, anchor)
        keys = []
        for token in tokens:
            cache_key = f"contest-image:{token}"
            key = self._card_image_keys.get(cache_key)
            if key is None:
                try:
                    async with asyncio.timeout(5):
                        data = await document.download_media(token)
                        key = await self.channel.upload_media(
                            MediaSource(kind="buffer", buffer=data), kind="image",
                        )
                except Exception:
                    LOGGER.warning("Contest image unavailable", exc_info=True)
                    continue
                if key:
                    self._card_image_keys[cache_key] = key
            if key:
                keys.append(key)
        return tuple(keys)

    async def append_contest_entry(
        self,
        *,
        wiki_token: str,
        entry_id: int,
        track_name: str,
        title: str,
        author_name: str,
        author_open_id: str | None = None,
        summary: str = "",
        link_url: str | None = None,
        image_path: str | None = None,
    ) -> dict[str, Any]:
        return await self._contest_document().append_entry(
            wiki_token=wiki_token,
            entry_id=entry_id,
            track_name=track_name,
            title=title,
            author_name=author_name,
            author_open_id=author_open_id,
            summary=summary,
            link_url=link_url,
            image_path=image_path,
        )
