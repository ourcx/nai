from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

StickerAction = Literal[
    "search", "next", "refine", "favorite", "unfavorite", "favorites", "favorite_send",
    "feedback", "label", "info", "backfill", "manage",
]
SEARCH_ACTIONS = frozenset({
    "search", "next", "refine", "favorite", "unfavorite", "favorites", "favorite_send", "feedback",
})
HandleSticker = Callable[[MessageContext, "StickerRequest"], Awaitable[ResponsePlan]]


@dataclass(frozen=True)
class StickerRequest:
    action: StickerAction
    text: str = ""


def parse_sticker_request(text: str) -> StickerRequest | None:
    stripped = text.strip()
    shortcuts: dict[str, StickerAction] = {
        "换一张": "next", "再换一张": "next", "收藏这张": "favorite",
        "收藏表情": "favorite", "取消收藏": "unfavorite", "取消收藏这张": "unfavorite",
        "不贴切": "feedback",
    }
    if stripped in shortcuts:
        return StickerRequest(shortcuts[stripped])
    for command, action in (
        ("我的表情", "favorites"), ("发表情", "favorite_send"), ("取消收藏", "unfavorite"),
    ):
        if stripped == command or stripped.startswith(command + " "):
            return StickerRequest(action, stripped[len(command):].strip())
    match = re.fullmatch(r"更(.{1,100}?)(?:一点|一些)[！!。]?", stripped)
    if match:
        return StickerRequest("refine", match.group(1).strip())
    match = re.fullmatch(r"(?:换成|调整找图)(?:\s+|[：:]\s*)(.+)", stripped)
    if match:
        return StickerRequest("refine", match.group(1).strip())
    if stripped == "表情信息":
        return StickerRequest("info")
    if stripped == "补全表情描述":
        return StickerRequest("backfill")
    if stripped in {"表情标注台", "表情后台", "标注后台"}:
        return StickerRequest("manage")
    match = re.fullmatch(r"标注表情(?:\s+|[：:]\s*)(.+)", stripped, flags=re.DOTALL)
    if match:
        return StickerRequest("label", match.group(1).strip())
    match = re.fullmatch(
        r"(?:找图|找表情|表情包)(?:\s+|[：:]\s*)(.+)",
        stripped,
        flags=re.DOTALL,
    )
    if match:
        return StickerRequest("search", match.group(1).strip())
    if stripped in {"找图", "找表情", "表情包", "标注表情"}:
        action: StickerAction = "label" if stripped == "标注表情" else "search"
        return StickerRequest(action)
    return None


class StickerFeature:
    name = "sticker_library"
    priority = 9_850
    workload = Workload.INLINE

    def __init__(self, handle_sticker: HandleSticker) -> None:
        self.handle_sticker = handle_sticker

    def _request_for(self, context: MessageContext) -> StickerRequest | None:
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_sticker_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_sticker(context, request)
