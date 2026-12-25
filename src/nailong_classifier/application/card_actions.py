"""交互卡片动作注册表：替代 bot.py 中硬编码的 action 分支。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .runtime import BotRuntime

CardActionHandler = Callable[[Any, "BotRuntime"], Awaitable[None]]


class CardActionRegistry:
    """按 action 名称注册并分发卡片回调事件。"""

    def __init__(self) -> None:
        self._handlers: dict[str, CardActionHandler] = {}

    def register(
        self,
        action_name: str,
        handler: CardActionHandler,
        *,
        replace: bool = False,
    ) -> None:
        key = action_name.strip()
        if not key:
            raise ValueError("action_name must not be empty")
        if key in self._handlers and not replace:
            raise ValueError(f"Duplicate card action handler: {key}")
        self._handlers[key] = handler

    def has(self, action_name: str) -> bool:
        return action_name in self._handlers

    def registered_actions(self) -> tuple[str, ...]:
        return tuple(self._handlers)

    async def dispatch(self, event: Any, runtime: BotRuntime) -> bool:
        value = getattr(event, "value", None)
        if not isinstance(value, Mapping):
            return False
        action = value.get("action")
        if not isinstance(action, str):
            return False
        handler = self._handlers.get(action)
        if handler is None:
            return False
        await handler(event, runtime)
        return True
