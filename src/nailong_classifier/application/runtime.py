"""Mod 运行时依赖容器：将 bot.py 的底层能力显式注入给 Mod。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

T = TypeVar("T")
DEFAULT_TIMEZONE: tzinfo = ZoneInfo("Asia/Shanghai")


@dataclass
class BotRuntime:
    """显式承载 Mod 运行所需的依赖与辅助能力。"""

    store: Any
    delivery: Any
    channel: Any
    platform: str
    chat_message_locks: dict[str, asyncio.Lock]
    banners: Mapping[str, Mapping[str, Any]]
    resolve_user_label: Callable[[str, str | None], Awaitable[tuple[str, str]]]
    resolve_milk_plan_label: Callable[[str, str, str | None], Awaitable[str]]
    upload_feishu_card_image: Callable[[bytes], Awaitable[str | None]]
    timezone: tzinfo = DEFAULT_TIMEZONE
    ai_dispatcher: Any = None
    multi_bot_orchestrator: Any = None
    services: Any = None
    responses: Any = None
    speech_dispatcher: Any = None
    work_scheduler: Any = None
    sticker_search: Any = None
    meme_knowledge: Any = None
    sticker_describer: Any = None
    args: Any = None
    asset_dir: Path | None = None
    reply: Callable[..., Awaitable[Any]] | None = None
    reply_card: Callable[..., Awaitable[Any]] | None = None
    reply_image: Callable[..., Awaitable[Any]] | None = None
    send_milk_image: Callable[..., Awaitable[Any]] | None = None
    send_text_with_optional_speech: Callable[..., Awaitable[Any]] | None = None
    resolve_target_image: Callable[..., Awaitable[Any]] | None = None
    resolve_analysis_image_url: Callable[..., Awaitable[Any]] | None = None
    extra_helpers: dict[str, Any] = field(default_factory=dict)

    def helper(self, name: str) -> Any:
        """按名称获取扩展辅助回调。"""
        return self.extra_helpers.get(name)

    def now(self) -> datetime:
        """返回运行时配置的当前时间。"""
        return datetime.now(self.timezone)

    def chat_lock(self, key: str) -> asyncio.Lock:
        """按会话或资源键获取并发锁。"""
        return self.chat_message_locks.setdefault(key, asyncio.Lock())

    def banner(self, key: str) -> Mapping[str, Any] | None:
        """按名称获取卡片横幅配置。"""
        return self.banners.get(key)

    async def run_blocking(self, func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        """在工作线程中执行同步存储或计算逻辑，避免阻塞事件循环。"""
        return await asyncio.to_thread(func, *args, **kwargs)

    async def update_card_message(
        self,
        message_id: str,
        card_payload: Mapping[str, Any],
    ) -> Any:
        """更新已发送的交互卡片。"""
        return await self.delivery.update_card(message_id, card_payload)

    async def send_message(
        self,
        chat_id: str,
        content: Mapping[str, Any],
        options: Mapping[str, Any] | None = None,
    ) -> Any:
        """向指定会话发送消息。"""
        return await self.delivery.send(chat_id, content, options)
