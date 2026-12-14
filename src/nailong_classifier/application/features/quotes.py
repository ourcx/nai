from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

QuoteAction = Literal["quote", "meme", "trending", "refresh"]
HandleQuote = Callable[[MessageContext, "QuoteRequest"], Awaitable[ResponsePlan]]


@dataclass(frozen=True)
class QuoteRequest:
    action: QuoteAction
    query: str = ""


def parse_quote_request(text: str) -> QuoteRequest | None:
    stripped = text.strip()
    if stripped in {"语录", "随机语录", "来句语录"}:
        return QuoteRequest("quote")
    match = re.fullmatch(r"语录(?:\s+|[：:]\s*)(.+)", stripped, flags=re.DOTALL)
    if match:
        return QuoteRequest("quote", match.group(1).strip())
    match = re.fullmatch(r"(?:查梗|梗)(?:\s+|[：:]\s*)(.+)", stripped, flags=re.DOTALL)
    if match:
        return QuoteRequest("meme", match.group(1).strip())
    if stripped == "热梗":
        return QuoteRequest("trending")
    if stripped == "刷新梗库":
        return QuoteRequest("refresh")
    return None


class QuoteFeature:
    name = "quote_archive"
    priority = 9_840
    workload = Workload.INLINE

    def __init__(self, handle_quote: HandleQuote) -> None:
        self.handle_quote = handle_quote

    def _request_for(self, context: MessageContext) -> QuoteRequest | None:
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_quote_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_quote(context, request)
