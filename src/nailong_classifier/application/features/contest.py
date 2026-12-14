from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ...domain.contest import resolve_track
from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

ContestAction = Literal[
    "overview",
    "promo",
    "showcase",
    "list",
    "register",
    "inspire",
    "cheer",
    "pitch",
    "feature",
    "spotlight",
]


@dataclass(frozen=True)
class ContestRequest:
    action: ContestAction
    track_key: str | None = None
    entry_id: int | None = None
    title: str = ""
    summary: str = ""
    link_url: str | None = None
    mention_all: bool = False


HandleRequest = Callable[[MessageContext, ContestRequest], Awaitable[ResponsePlan]]

_URL_RE = re.compile(r"https?://\S+")


def parse_contest_request(text: str) -> ContestRequest | None:
    stripped = text.strip()
    if not stripped:
        return None

    # 1. 活动总览 / 规则 / 赛道
    if re.fullmatch(
        r"(?:奶蛙大赛|奶蛙创作大赛|创作大赛|活动|活动介绍|活动说明|大赛|大赛介绍|大赛规则|怎么投稿|投稿通道|赛道)",
        stripped,
    ):
        return ContestRequest(action="overview")

    # 2. 手动推广活动
    promo_match = re.fullmatch(
        r"(?:推广活动|宣传活动|发活动公告|活动宣传|安利活动|活动推广)(?:\s+(.*))?",
        stripped,
    )
    if promo_match:
        tail = (promo_match.group(1) or "").strip()
        mention_all = any(tok in tail for tok in ("@所有人", "艾特所有人", "all"))
        return ContestRequest(action="promo", mention_all=mention_all)

    # 3. 创作灵感 / 选题助手
    inspire_match = re.fullmatch(
        r"(?:创作灵感|来个灵感|大赛灵感|奶蛙灵感|帮我选题|选题|给我灵感)(?:[\s：:]+(.*))?",
        stripped,
    )
    if inspire_match:
        track = resolve_track(inspire_match.group(1))
        return ContestRequest(action="inspire", track_key=track.key if track else None)

    # 4. 登记作品：<赛道> <作品名> [链接/简介]
    reg_match = re.fullmatch(
        r"(?:登记作品|提交作品|投稿登记|作品登记)[\s：:]+(.+)",
        stripped,
        flags=re.DOTALL,
    )
    if reg_match:
        body = reg_match.group(1).strip()
        url_match = _URL_RE.search(body)
        link_url = url_match.group(0) if url_match else None
        without_url = _URL_RE.sub("", body).strip()
        parts = without_url.split(None, 2)
        if not parts:
            return ContestRequest(action="register")
        track = resolve_track(parts[0])
        if track is None:
            return ContestRequest(action="register")
        title = parts[1].strip("《》「」\"'") if len(parts) >= 2 else ""
        summary = parts[2].strip() if len(parts) >= 3 else ""
        return ContestRequest(
            action="register",
            track_key=track.key,
            title=title,
            summary=summary,
            link_url=link_url,
        )

    # 5. 作品列表
    list_match = re.fullmatch(
        r"(?:作品列表|参赛作品|作品墙|作品榜|大赛作品)(?:[\s：:]+(.*))?",
        stripped,
    )
    if list_match:
        track = resolve_track(list_match.group(1))
        return ContestRequest(action="list", track_key=track.key if track else None)

    # 6. 展示作品 / 看作品 [编号或赛道]
    show_match = re.fullmatch(
        r"(?:展示作品|随机作品|看作品|展播作品|来个作品)(?:[\s：:]+#?(.+))?",
        stripped,
    )
    if show_match:
        arg = (show_match.group(1) or "").strip()
        if arg.isdigit():
            return ContestRequest(action="showcase", entry_id=int(arg))
        track = resolve_track(arg) if arg else None
        return ContestRequest(action="showcase", track_key=track.key if track else None)

    # 7. 给作品打 call / 应援
    cheer_match = re.fullmatch(
        r"(?:给\s*#?(\d+)\s*号?(?:打call|打Call|应援|加油)|(?:打call|打Call|应援|支持作品)[\s：:]+#?(\d+)号?)",
        stripped,
        flags=re.IGNORECASE,
    )
    if cheer_match:
        entry_id = int(cheer_match.group(1) or cheer_match.group(2))
        return ContestRequest(action="cheer", entry_id=entry_id)

    # 8. 生成拉票文案
    pitch_match = re.fullmatch(
        r"(?:帮我拉票|拉票|拉票文案|生成拉票)[\s：:]+#?(\d+)号?",
        stripped,
    )
    if pitch_match:
        return ContestRequest(action="pitch", entry_id=int(pitch_match.group(1)))

    # 9. 标记优质/精选作品（进入冠名播放优先池）
    feat_match = re.fullmatch(
        r"(?:标优质|设为优质|优质作品|精选作品|加精作品)[\s：:]+#?(\d+)号?",
        stripped,
    )
    if feat_match:
        return ContestRequest(action="feature", entry_id=int(feat_match.group(1)))

    # 10. 立即冠名播放某作品（或随机优质作品）
    spot_match = re.fullmatch(
        r"(?:冠名播放|冠名展播|播放作品|优质展播)(?:[\s：:]+#?(\d+)号?)?",
        stripped,
    )
    if spot_match:
        eid = int(spot_match.group(1)) if spot_match.group(1) else None
        return ContestRequest(action="spotlight", entry_id=eid)

    return None


class ContestFeature:
    """第一届奶蛙创作大赛：活动推广、作品登记/展播、创作灵感、打call与拉票。"""

    name = "contest"
    priority = 9_938
    workload = Workload.BACKGROUND

    def __init__(self, handle_request: HandleRequest) -> None:
        self.handle_request = handle_request

    def _request_for(self, context: MessageContext) -> ContestRequest | None:
        # 奶蛙创作大赛依托飞书文档与画板生态，仅在飞书开放；QQ 群已下线大赛功能。
        if context.platform != "feishu":
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return parse_contest_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_request(context, request)
