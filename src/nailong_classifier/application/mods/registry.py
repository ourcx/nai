"""ModRegistry：统一管理 Mod 注册、路由适配、自动帮助生成与 AI 工具目录导出。"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..context import MessageContext
from ..features.base import FeatureHandler, Workload
from ..response import ResponsePlan
from .base import BotMod

if TYPE_CHECKING:
    from ..card_actions import CardActionRegistry
    from ..runtime import BotRuntime


class _ModFeatureAdapter:
    """将 BotMod 包装为 FeatureRouter 可消费的 FeatureHandler。"""

    def __init__(self, mod: BotMod, runtime: BotRuntime) -> None:
        self._mod = mod
        self._runtime = runtime
        self.name = mod.mod_id
        self.priority = mod.priority
        self.workload = mod.spec.workload if hasattr(mod, "spec") else Workload.INLINE

    def matches(self, context: MessageContext) -> bool:
        return self._mod.matches(context)

    async def handle(self, context: MessageContext) -> ResponsePlan:
        return await self._mod.handle(context, self._runtime)


class ModRegistry:
    """集中管理所有已注册 BotMod，提供路由、帮助与 AI 发现能力。"""

    def __init__(self, mods: Iterable[BotMod] = ()) -> None:
        self._mods: list[BotMod] = []
        self._by_id: dict[str, BotMod] = {}
        for mod in mods:
            self.register(mod)

    def register(self, mod: BotMod) -> None:
        mod_id = mod.mod_id.strip()
        if not mod_id:
            raise ValueError("mod_id must not be empty")
        if mod_id in self._by_id:
            raise ValueError(f"Duplicate mod_id: {mod_id}")
        self._by_id[mod_id] = mod
        self._mods.append(mod)
        self._mods.sort(key=lambda item: item.priority, reverse=True)

    def mods(self) -> tuple[BotMod, ...]:
        return tuple(self._mods)

    def get(self, mod_id: str) -> BotMod | None:
        return self._by_id.get(mod_id)

    def to_feature_handlers(self, runtime: BotRuntime) -> tuple[FeatureHandler, ...]:
        return tuple(_ModFeatureAdapter(mod, runtime) for mod in self._mods)

    def help_entries_for_section(
        self,
        section: str,
        now: datetime | None = None,
    ) -> tuple[str, ...]:
        blocks: list[str] = []
        for mod in self._mods:
            if mod.category != section:
                continue
            for entry in mod.help_entries:
                if entry.is_visible(now):
                    blocks.append(entry.format_block())
        return tuple(blocks)

    def help_text_for_section(
        self,
        section: str,
        now: datetime | None = None,
    ) -> str:
        return "\n\n".join(self.help_entries_for_section(section, now=now))

    def export_ai_catalog(self, now: datetime | None = None) -> list[dict[str, Any]]:
        catalog: list[dict[str, Any]] = []
        for mod in self._mods:
            tool = mod.ai_cues
            if tool is None or not tool.is_visible(now):
                continue
            catalog.append(
                {
                    "mod_id": mod.mod_id,
                    "name": mod.name,
                    "category": mod.category,
                    "cues": list(tool.cues),
                    "description": tool.description,
                    "example": tool.example,
                }
            )
        return catalog

    def register_card_actions(
        self,
        card_registry: CardActionRegistry,
        runtime: BotRuntime | None = None,
    ) -> None:
        _ = runtime  # 保留参数签名，兼容需要绑定 runtime 的调用方
        for mod in self._mods:
            for action_name, handler in mod.card_actions.items():
                card_registry.register(action_name, handler)
