from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

HandleFluxRoast = Callable[[MessageContext, "FluxRoastRequest"], Awaitable[ResponsePlan]]


@dataclass(frozen=True)
class FluxRoastRequest:
    topic: str = ""


_DIRECT_TRIGGERS = re.compile(
    r"^(?:黑(?:一下|一顿|死)?|吐槽|骂(?:一下)?|拷打|薄纱|锐评|开喷|喷(?:一下)?)\s*flux(?:\s+|[：:]\s*)?(.*)$",
    flags=re.IGNORECASE | re.DOTALL,
)
_FLUX_PREFIX_TRIGGERS = re.compile(
    r"^flux\s*(?:笑话|罪状|吐槽|黑料|误报|乱来|傻逼|智障|垃圾|抽象|干的好事)(?:\s+|[：:]\s*)?(.*)$",
    flags=re.IGNORECASE | re.DOTALL,
)


def parse_flux_roast_request(text: str) -> FluxRoastRequest | None:
    stripped = text.strip()
    if not stripped:
        return None
    for pattern in (_DIRECT_TRIGGERS, _FLUX_PREFIX_TRIGGERS):
        match = pattern.fullmatch(stripped)
        if match:
            topic = match.group(1).strip()
            return FluxRoastRequest(topic=topic)
    return None


class FluxRoastFeature:
    name = "flux_roast"
    priority = 9_835
    workload = Workload.INLINE

    def __init__(self, handle_roast: HandleFluxRoast) -> None:
        self.handle_roast = handle_roast

    def _request_for(self, context: MessageContext) -> FluxRoastRequest | None:
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_flux_roast_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_roast(context, request)
