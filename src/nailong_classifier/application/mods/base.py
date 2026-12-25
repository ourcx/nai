"""可插拔 BotMod 协议与元数据定义。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from ..context import MessageContext
from ..features.base import Workload
from ..response import ResponsePlan

if TYPE_CHECKING:
    from ..runtime import BotRuntime

CardActionHandler = Callable[[Any, "BotRuntime"], Awaitable[None]]
ActivePredicate = Callable[[datetime], bool]


@dataclass(frozen=True)
class ModHelpEntry:
    """Mod 在帮助文档中展示的一条玩法说明。"""

    command: str
    description: str
    examples: tuple[str, ...] = ()
    is_active: ActivePredicate | None = None

    def is_visible(self, now: datetime | None = None) -> bool:
        if self.is_active is None:
            return True
        return bool(self.is_active(now or datetime.now()))

    def format_block(self) -> str:
        return f"{self.command}\n{self.description}"


@dataclass(frozen=True)
class ModAITool:
    """暴露给 AI 路由器（如 Qwen）的 Mod 语义线索与示例指令。"""

    cues: tuple[str, ...]
    description: str
    example: str
    is_active: ActivePredicate | None = None

    def is_visible(self, now: datetime | None = None) -> bool:
        if self.is_active is None:
            return True
        return bool(self.is_active(now or datetime.now()))


@dataclass(frozen=True)
class ModSpec:
    """Mod 的声明式元信息。"""

    mod_id: str
    name: str
    category: str
    priority: int = 10_000
    workload: Workload = Workload.INLINE
    help_entries: tuple[ModHelpEntry, ...] = ()
    ai_cues: ModAITool | None = None


@runtime_checkable
class BotMod(Protocol):
    """一个自包含的玩法 Mod：声明帮助、AI 线索、卡片回调与消息处理逻辑。"""

    spec: ModSpec

    @property
    def mod_id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def category(self) -> str: ...

    @property
    def priority(self) -> int: ...

    @property
    def help_entries(self) -> tuple[ModHelpEntry, ...]: ...

    @property
    def ai_cues(self) -> ModAITool | None: ...

    @property
    def card_actions(self) -> Mapping[str, CardActionHandler]: ...

    def matches(self, context: MessageContext) -> bool: ...

    async def handle(self, context: MessageContext, runtime: BotRuntime) -> ResponsePlan: ...


class BaseBotMod:
    """BotMod 的默认基类，自动转发 ModSpec 属性。"""

    spec: ModSpec

    @property
    def mod_id(self) -> str:
        return self.spec.mod_id

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def category(self) -> str:
        return self.spec.category

    @property
    def priority(self) -> int:
        return self.spec.priority

    @property
    def help_entries(self) -> tuple[ModHelpEntry, ...]:
        return self.spec.help_entries

    @property
    def ai_cues(self) -> ModAITool | None:
        return self.spec.ai_cues

    @property
    def card_actions(self) -> Mapping[str, CardActionHandler]:
        return {}
