from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext, target_mentions
from ..response import ResponsePlan
from .base import Workload
from .intent import detect_intent


MilkNetworkAction = Literal["leaderboard", "genealogy", "affinity"]


@dataclass(frozen=True)
class MilkNetworkRequest:
    action: MilkNetworkAction
    target_user_id: str | None = None
    target_name: str | None = None


HandleRequest = Callable[[MessageContext, MilkNetworkRequest], Awaitable[ResponsePlan]]


def _parse_network_request(context: MessageContext) -> MilkNetworkRequest | None:
    text = context.text.strip()
    for mention in context.mentions:
        if mention.is_bot and mention.name:
            text = text.replace(f"@{mention.name}", "").replace(mention.name, "")
    text = text.strip()

    if re.fullmatch(
        r"(?:奶(?:家人)?(?:CP|cp)榜|奶(?:家人)?关系网|群奶关系网|(?:CP|cp)榜|奶家人CP)",
        text,
    ):
        return MilkNetworkRequest(action="leaderboard")

    if re.fullmatch(
        r"(?:我的)?(?:奶族谱|奶家人族谱|奶关系网?|关系网|配对记录|搭子记录)",
        text,
    ):
        return MilkNetworkRequest(action="genealogy")

    affinity_match = re.fullmatch(
        r"(?:我和\s*(.*?)\s*(?:的)?(?:奶)?缘分|(?:查|看)?(?:奶)?缘分(?:[\s：:]+(.*))?)",
        text,
    )
    if affinity_match:
        target_id: str | None = None
        target_name: str | None = None
        for mention in target_mentions(context):
            target_id = mention.user_id
            target_name = (mention.name or "").strip() or None
            break
        if target_name is None:
            raw_name = (affinity_match.group(1) or affinity_match.group(2) or "").strip()
            raw_name = raw_name.lstrip("@").strip()
            target_name = raw_name or None
        return MilkNetworkRequest(
            action="affinity",
            target_user_id=target_id,
            target_name=target_name,
        )

    # 粗匹配意图识别兜底。
    mentions = target_mentions(context)
    rough_text = text
    for mention in mentions:
        if mention.name:
            rough_text = rough_text.replace(f"@{mention.name}", "").replace(mention.name, "")
    intent = detect_intent(rough_text, has_target=bool(mentions))
    if intent is None:
        return None
    if intent.name in {"leaderboard", "genealogy"}:
        return MilkNetworkRequest(action=intent.name)  # type: ignore[arg-type]
    if intent.name == "affinity":
        return MilkNetworkRequest(
            action="affinity",
            target_user_id=mentions[0].user_id,
            target_name=(mentions[0].name or None),
        )
    return None


class MilkNetworkFeature:
    """奶家人关系网：CP 榜、个人奶族谱与双人缘分查询。"""

    name = "milk_network"
    priority = 9_930
    workload = Workload.INLINE

    def __init__(self, handle_request: HandleRequest) -> None:
        self.handle_request = handle_request

    def _request_for(self, context: MessageContext) -> MilkNetworkRequest | None:
        if context.content_type not in {"text", "post"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return _parse_network_request(context)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_request(context, request)
