"""黑 Flux 吐槽 Mod：奶龙毒舌锐评 Flux，支持按主题与去重历史输出。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...domain.flux_roast import format_flux_roast
from ..context import MessageContext
from ..features.base import Workload
from ..features.flux_roast import FluxRoastRequest, parse_flux_roast_request
from ..response import MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime


class FluxRoastMod(BaseBotMod):
    """奶龙毒舌黑 Flux 吐槽 Mod。"""

    spec = ModSpec(
        mod_id="flux_roast",
        name="黑Flux吐槽",
        category="创作",
        priority=9_835,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="黑flux / 黑flux 主题",
                description=(
                    "随机来一句奶龙毒舌黑 Flux 吐槽；可指定 身份 / 误报 / 重复 / 范围，"
                    "或发「黑flux 列表」。"
                ),
                examples=("黑flux", "黑flux 误报", "黑flux 列表"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("黑flux", "吐槽flux", "骂flux", "flux笑话", "flux罪状", "锐评flux"),
            description="随机输出一句奶龙毒舌吐槽 Flux 的段子（可指定主题：身份/误报/重复/范围）",
            example="黑flux",
        ),
    )

    def __init__(self, *, max_history_per_chat: int = 20) -> None:
        self._max_history_per_chat = max_history_per_chat
        self._recent_roasts: dict[str, list[str]] = {}

    def _request_for(self, context: MessageContext) -> FluxRoastRequest | None:
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_flux_roast_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        _ = runtime
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        options = {"reply_to": context.message_id}
        history = self._recent_roasts.setdefault(context.chat_id, [])
        text, raw_line = format_flux_roast(request.topic, recent=history)
        if raw_line:
            if raw_line in history:
                history.remove(raw_line)
            history.append(raw_line)
            if len(history) > self._max_history_per_chat:
                del history[: -self._max_history_per_chat]
        return ResponsePlan(
            messages=(MessageAction(content={"text": text}, options=options),),
            handled=True,
        )
