from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload
from .intent import detect_intent


DubVoiceOverride = Literal["nailong", "naiwa", "nainiang"] | None


@dataclass(frozen=True)
class StickerDubRequest:
    voice_override: DubVoiceOverride = None


HandleRequest = Callable[[MessageContext, StickerDubRequest], Awaitable[ResponsePlan]]

_VOICE_MAP: dict[str, Literal["nailong", "naiwa", "nainiang"]] = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "奶娃": "naiwa",
    "奶娘": "nainiang",
}


def _parse_dub_request(text: str) -> StickerDubRequest | None:
    stripped = text.strip()
    match = re.fullmatch(
        r"(?:给这张图|给这图|给图|这张图|奶图|看图|(奶龙|奶蛙|奶娃|奶娘))?配音",
        stripped,
    )
    if not match:
        rough = detect_intent(stripped, has_target=False)
        if rough is not None and rough.name == "dub":
            return StickerDubRequest(voice_override=rough.voice)  # type: ignore[arg-type]
        return None
    prefix = match.group(1)
    return StickerDubRequest(voice_override=_VOICE_MAP.get(prefix) if prefix else None)


class StickerDubFeature:
    """回复或附带奶图时，用对应角色音色看图配音。"""

    name = "sticker_dub"
    priority = 9_940
    workload = Workload.BACKGROUND

    def __init__(self, handle_request: HandleRequest) -> None:
        self.handle_request = handle_request

    def _request_for(self, context: MessageContext) -> StickerDubRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return _parse_dub_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_request(context, request)
