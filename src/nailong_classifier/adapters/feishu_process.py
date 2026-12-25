from __future__ import annotations

import asyncio
import ctypes
import gc
import logging
import os
import socket
import subprocess
import sys
import uuid
from collections import OrderedDict
from contextlib import suppress
from dataclasses import replace
from multiprocessing.connection import Connection
from typing import Any

from .base import ErrorCode, Handler, IdentityScope, Message, SendError, SendResult

LOGGER = logging.getLogger(__name__)
CATALOG_METHODS = {
    "resolve_target_column", "list_section_image_tokens", "download_media",
    "create_image_block", "upload_image", "replace_image",
}
_HEAVY_WORKER_METHODS = frozenset({"catalog", "download_target", "send"})


def _trim_worker_memory() -> None:
    """释放飞书子进程中已回收的大块媒体/文档缓冲区，防止 glibc arena 持续膨胀。"""
    gc.collect()
    with suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _worker(connection, scope: IdentityScope, credentials: dict[str, str]) -> None:
    """每个进程只加载一个飞书长连接，规避 SDK 模块级全局 loop 的争用。"""
    # spawn 不继承主进程日志配置，显式启用才能看到入群事件的接收诊断。
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("Lark").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from .feishu import FeishuAdapter

    async def serve() -> None:
        adapter = FeishuAdapter(scope, **credentials)
        send_lock = asyncio.Lock()
        natives: OrderedDict[str, Any] = OrderedDict()
        acknowledgements: dict[str, asyncio.Future] = {}
        documents: dict[tuple[str, str], Any] = {}
        commands: set[asyncio.Task] = set()
        heavy_call_count = 0

        async def send(frame) -> None:
            async with send_lock:
                await asyncio.to_thread(connection.send, frame)

        def subscribe(event: str) -> None:
            async def forward(payload) -> None:
                if isinstance(payload, Message):
                    natives[payload.message_id] = payload.native
                    if len(natives) > 1024:
                        natives.popitem(last=False)
                    payload = replace(payload, native=None)
                elif event == "error":
                    # SDK 异常对象可能带不可序列化的线程/客户端引用。
                    payload = SendError("unknown", "Feishu SDK error")
                elif event == "reject":
                    payload = {"reason": str(payload.reason)}
                event_id = uuid.uuid4().hex
                acknowledgement = asyncio.get_running_loop().create_future()
                acknowledgements[event_id] = acknowledgement
                try:
                    await send(("event", event_id, event, payload))
                    await acknowledgement
                finally:
                    acknowledgements.pop(event_id, None)
            adapter.on(event, forward)

        for event in ("message", "members_added", "card_action", "error", "reject"):
            subscribe(event)

        async def execute(request_id, method, args, kwargs) -> None:
            try:
                if method == "catalog":
                    document_id, section_id, operation, *parameters = args
                    if operation not in CATALOG_METHODS:
                        raise ValueError("Unsupported catalog operation")
                    key = (document_id, section_id)
                    if key not in documents:
                        documents[key] = adapter.catalog_document(*key)
                    result = await getattr(documents[key], operation)(*parameters, **kwargs)
                else:
                    if method not in {
                        "connect", "resolve", "get_chat_members", "get_recent_stickers", "send",
                        "send_to_user", "upload_card_image",
                        "resolve_image_target", "resolve_quoted_message", "recover_image_target",
                        "download_target", "image_url_for_analysis", "resolve_avatar",
                        "update_card", "close", "append_contest_entry", "count_contest_submissions",
                        "resolve_real_name", "list_contest_submissions", "contest_image_keys",
                    }:
                        raise ValueError("Unsupported adapter operation")
                    if method in {"resolve_image_target", "resolve_quoted_message"}:
                        message = args[0]
                        args = (replace(message, native=natives.get(message.message_id)),)
                    result = await getattr(adapter, method)(*args, **kwargs)
                await send(("result", request_id, True, result))
            except Exception as exc:
                # 不把 SDK 请求、密钥或原始异常对象序列化回主进程，仅记摘要日志便于排障。
                summary = str(exc)[:240]
                LOGGER.warning(
                    "Feishu worker %s failed (%s): %s",
                    method,
                    type(exc).__name__,
                    summary,
                )
                suffix = ": bot_not_in_chat" if "out of the chat" in summary.lower() else ""
                await send(("result", request_id, False, f"Feishu {method} failed{suffix}"))
            finally:
                nonlocal heavy_call_count
                if method in _HEAVY_WORKER_METHODS:
                    heavy_call_count += 1
                    if heavy_call_count >= 10:
                        heavy_call_count = 0
                        _trim_worker_memory()

        try:
            while True:
                frame = await asyncio.to_thread(connection.recv)
                if frame[0] == "ack":
                    pending = acknowledgements.get(frame[1])
                    if pending and not pending.done():
                        pending.set_result(None)
                    continue
                _, request_id, method, args, kwargs = frame
                if method == "close":
                    await execute(request_id, method, args, kwargs)
                    break
                task = asyncio.create_task(execute(request_id, method, args, kwargs))
                commands.add(task)
                task.add_done_callback(commands.discard)
        except (EOFError, OSError):
            pass
        finally:
            for task in commands:
                task.cancel()
            await adapter.close()
            connection.close()

    asyncio.run(serve())


class RemoteCatalogDocument:
    """文档同步仍由飞书 SDK 执行；后端只使用既有文档操作接口。"""

    def __init__(self, adapter, document_id: str, section_id: str) -> None:
        self.adapter = adapter
        self.document_id = document_id
        self.section_id = section_id

    def client_token(self, asset_sha256: str, operation: str) -> str:
        # 与 CatalogDocumentClient 相同的 UUID5 契约；不需导入 SDK。
        namespace = uuid.UUID("ea1d63de-e022-4c79-86d9-0935f6c77ceb")
        return str(uuid.uuid5(namespace, f"{self.document_id}:{asset_sha256}:{operation}"))

    def __getattr__(self, operation: str):
        if operation not in CATALOG_METHODS:
            raise AttributeError(operation)

        async def invoke(*args, **kwargs):
            return await self.adapter._rpc(
                "catalog", self.document_id, self.section_id, operation, *args, **kwargs
            )
        return invoke


class _WorkerProcess:
    """兼容 multiprocessing.Process 最小接口（pid / is_alive / wait / terminate / kill）。"""

    def __init__(self, popen: subprocess.Popen) -> None:
        self._popen = popen

    @property
    def pid(self) -> int:
        return self._popen.pid

    def is_alive(self) -> bool:
        return self._popen.poll() is None

    def wait(self, timeout: float | None = None) -> int:
        return self._popen.wait(timeout=timeout)

    def terminate(self) -> None:
        self._popen.terminate()

    def kill(self) -> None:
        self._popen.kill()


class ProcessFeishuAdapter:
    """多飞书实例时的 SDK 进程代理，模型与业务状态始终留在主进程。"""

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
        self._credentials = {
            "app_id": app_id,
            "app_secret": app_secret,
            "gateway_url": gateway_url,
            "gateway_token": gateway_token,
        }
        self._connection = None
        self._process = None
        self._reader = None
        self._send_lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()
        self._handlers: dict[str, Handler] = {}
        self._pending: dict[str, asyncio.Future] = {}
        self._events: set[asyncio.Task] = set()

    def on(self, event: str, handler: Handler) -> None:
        self._handlers[event] = handler

    async def image_url_for_analysis(self, image_bytes: bytes) -> str | None:
        return await self._rpc("image_url_for_analysis", image_bytes)

    async def _start(self) -> None:
        async with self._start_lock:
            if self._process is not None:
                return
            # 通过轻量独立子进程直接启动本模块，避免 multiprocessing.spawn 重导 __main__（bot.py）
            # 把 torch/timm 整套推理依赖也加载进飞书子进程（白占 ~370 MB 内存）。
            parent_sock, child_sock = socket.socketpair()
            try:
                parent_fd = os.dup(parent_sock.fileno())
                child_fd = child_sock.fileno()
                connection = Connection(parent_fd)
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "nailong_classifier.adapters.feishu_process",
                        str(child_fd),
                    ],
                    pass_fds=(child_fd,),
                )
            finally:
                parent_sock.close()
                child_sock.close()
            try:
                await asyncio.to_thread(connection.send, (self.scope, self._credentials))
            except Exception:
                connection.close()
                process.terminate()
                raise
            self._connection = connection
            self._process = _WorkerProcess(process)
            self._reader = asyncio.create_task(self._receive())

    async def _send(self, frame) -> None:
        async with self._send_lock:
            await asyncio.to_thread(self._connection.send, frame)

    async def _dispatch(self, event_id: str, event: str, payload: Any) -> None:
        try:
            handler = self._handlers.get(event)
            if handler:
                if event == "reject":
                    # 兼容业务现有的 reason 属性。
                    from types import SimpleNamespace

                    payload = SimpleNamespace(**payload)
                await handler(payload)
        except Exception:
            LOGGER.exception("Feishu event handling failed instance=%s", self.scope.instance_id)
        finally:
            with suppress(EOFError, OSError):
                await self._send(("ack", event_id))

    async def _receive(self) -> None:
        try:
            while True:
                frame = await asyncio.to_thread(self._connection.recv)
                if frame[0] == "event":
                    task = asyncio.create_task(self._dispatch(*frame[1:]))
                    self._events.add(task)
                    task.add_done_callback(self._events.discard)
                else:
                    _, request_id, success, result = frame
                    future = self._pending.get(request_id)
                    if future and not future.done():
                        if success:
                            future.set_result(result)
                        else:
                            future.set_exception(RuntimeError(result))
        except (EOFError, OSError):
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(RuntimeError("Feishu SDK worker disconnected"))

    async def _rpc(self, method: str, *args, **kwargs):
        await self._start()
        request_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send(("call", request_id, method, args, kwargs))
            # connect 是长连接生命周期，其余 API 有界等待。
            if method == "connect":
                return await future
            return await asyncio.wait_for(future, timeout=60)
        finally:
            self._pending.pop(request_id, None)

    async def connect(self) -> None:
        await self._rpc("connect")

    async def resolve(self, user_id: str, *, fallback: str = "神秘奶友") -> str:
        return await self._rpc("resolve", user_id, fallback=fallback)

    async def resolve_avatar(self, user_id: str) -> str | None:
        return await self._rpc("resolve_avatar", user_id)

    async def resolve_real_name(self, user_id: str) -> str | None:
        return await self._rpc("resolve_real_name", user_id)

    async def get_chat_members(self, chat_id: str):
        return await self._rpc("get_chat_members", chat_id)

    async def get_recent_stickers(self, chat_id: str):
        return await self._rpc("get_recent_stickers", chat_id)

    async def resolve_image_target(self, message: Message):
        return await self._rpc("resolve_image_target", message)

    async def resolve_quoted_message(self, message: Message):
        return await self._rpc("resolve_quoted_message", message)

    async def recover_image_target(self, message_id: str):
        return await self._rpc("recover_image_target", message_id)

    async def download_target(self, target):
        return await self._rpc("download_target", target)

    async def send(self, chat_id: str, content: dict, options: dict | None = None):
        try:
            return await self._rpc("send", chat_id, content, options)
        except TimeoutError:
            return SendResult(False, error=SendError(ErrorCode.SEND_TIMEOUT))

    async def update_card(self, message_id: str, card: dict):
        return await self._rpc("update_card", message_id, card)

    async def send_to_user(self, user_open_id: str, content: dict):
        try:
            return await self._rpc("send_to_user", user_open_id, content)
        except TimeoutError:
            return SendResult(False, error=SendError(ErrorCode.SEND_TIMEOUT))

    async def upload_card_image(self, source, *, cache_key: str | None = None) -> str | None:
        normalized = str(source) if not isinstance(source, bytes) else source
        return await self._rpc("upload_card_image", normalized, cache_key=cache_key)

    def catalog_document(self, document_id: str, section_block_id: str):
        return RemoteCatalogDocument(self, document_id, section_block_id)

    async def append_contest_entry(self, **kwargs):
        return await self._rpc("append_contest_entry", **kwargs)

    async def count_contest_submissions(self, wiki_tokens: tuple[str, ...]) -> dict[str, int]:
        return await self._rpc("count_contest_submissions", wiki_tokens)

    async def list_contest_submissions(self, wiki_tokens: tuple[str, ...]):
        return await self._rpc("list_contest_submissions", wiki_tokens)

    async def contest_image_keys(
        self, document_id: str, anchor: str, tokens: tuple[str, ...],
    ) -> tuple[str, ...]:
        return await self._rpc("contest_image_keys", document_id, anchor, tokens)

    async def close(self) -> None:
        if self._process is None:
            return
        with suppress(Exception):
            await asyncio.wait_for(self._rpc("close"), timeout=8)
        self._connection.close()
        with suppress(subprocess.TimeoutExpired):
            await asyncio.to_thread(self._process.wait, 2)
        if self._process.is_alive():
            self._process.terminate()
            with suppress(subprocess.TimeoutExpired):
                await asyncio.to_thread(self._process.wait, 2)
        if self._process.is_alive():
            self._process.kill()
            with suppress(subprocess.TimeoutExpired):
                await asyncio.to_thread(self._process.wait, 2)
        for task in self._events:
            task.cancel()
        if self._events:
            await asyncio.gather(*self._events, return_exceptions=True)
        if self._reader:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader


def _main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        raise SystemExit("feishu_process worker requires an inherited connection fd")
    connection = Connection(int(sys.argv[1]))
    scope, credentials = connection.recv()
    _worker(connection, scope, credentials)


if __name__ == "__main__":
    _main()
