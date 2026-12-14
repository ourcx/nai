from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

PixelLabelOverride = Literal["nailong", "naiwa"] | None


@dataclass(frozen=True)
class PixelArtRequest:
    label_override: PixelLabelOverride = None
    width: int | None = None


HandleRequest = Callable[[MessageContext, PixelArtRequest], Awaitable[ResponsePlan]]

_LABEL_MAP: dict[str, Literal["nailong", "naiwa"]] = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "奶娃": "naiwa",
}

_PIXEL_CMD_RE = re.compile(
    r"^(?:(?:把这张图|把这图|这张图|这图|奶图)?(?:转成|转为|转)?)"
    r"(?:(?:像素(?:化|画|图|奶图|消息)?|字符(?:画|奶图|图))|(?:像素|字符)(奶龙|奶蛙|奶娃))"
    r"(?:\s+(\d{1,2}))?$"
)


def parse_pixel_art_request(text: str) -> PixelArtRequest | None:
    stripped = text.strip()
    if not stripped:
        return None
    match = _PIXEL_CMD_RE.fullmatch(stripped)
    if not match:
        return None
    label_word = match.group(1)
    width_raw = match.group(2)
    width = int(width_raw) if width_raw else None
    return PixelArtRequest(
        label_override=_LABEL_MAP.get(label_word) if label_word else None,
        width=width,
    )


class PixelArtFeature:
    """将回复/附带的图片或随机奶图转换为飞书彩色像素画卡片。"""

    name = "pixel_art"
    priority = 9_935
    workload = Workload.BACKGROUND

    def __init__(self, handle_request: HandleRequest) -> None:
        self.handle_request = handle_request

    def _request_for(self, context: MessageContext) -> PixelArtRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return parse_pixel_art_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_request(context, request)
