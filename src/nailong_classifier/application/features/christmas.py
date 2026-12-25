"""奶家圣诞特别篇 Feature：赛博平安果与挂圣诞袜命令匹配与派发。"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MentionRef, MessageContext, target_mentions
from ..response import ResponsePlan
from .base import Workload

LOGGER = logging.getLogger(__name__)

ChristmasAction = Literal[
    "hub",
    "send_apple",
    "bite_apple",
    "my_apples",
    "apple_leaderboard",
    "hang_stocking",
    "open_stocking",
]
HandleChristmasEvent = Callable[
    [MessageContext, "ChristmasEventRequest"], Awaitable[ResponsePlan]
]


@dataclass(frozen=True)
class ChristmasEventRequest:
    action: ChristmasAction
    target: MentionRef | None = None
    text_arg: str = ""
    apple_id: str = ""


_HUB_EXACT = re.compile(
    r"^(?:看看|打开|查看|进入)?\s*"
    r"(?:奶家)?(?:圣诞特别篇|圣诞活动|圣诞树|圣诞许愿墙|圣诞袜墙|平安果活动)"
    r"(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)
_SEND_APPLE_PREFIX = re.compile(
    r"^(?:送个|送一颗|送一个|送|发个|发一颗|发|寄个|寄一颗|寄)?\s*"
    r"(?:赛博)?平安果"
    r"(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_BITE_APPLE_PREFIX = re.compile(
    r"^(?:咬一口|咬开|咬|吃一口|吃|拆开|拆)\s*(?:赛博)?平安果"
    r"(?:(?:\s+|[：:]\s*)#?([a-z0-9_-]{3,24}))?$",
    flags=re.IGNORECASE,
)
_MY_APPLES_EXACT = re.compile(
    r"^(?:看看|查下|查一下|查看)?\s*(?:我的)?(?:赛博)?平安果(?:记录|背包|袋|盒)?(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)
_APPLE_LEADERBOARD_EXACT = re.compile(
    r"^(?:看看|查下|查一下|查看)?(?:本群|群里)?\s*"
    r"(?:赛博)?平安果(?:排行)?榜(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)
_HANG_STOCKING_PREFIX = re.compile(
    r"^(?:挂一只|挂个|挂|放一只|放个)?(?:圣诞袜|圣诞许愿|许愿袜)"
    r"(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_OPEN_STOCKING_EXACT = re.compile(
    r"^(?:拆开|拆|打开|开|领|领取)\s*(?:我的)?(?:圣诞袜|圣诞礼物|圣诞礼盒|圣诞回礼)"
    r"(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)

# 避免裸词「平安果」误吞彩蛋口令「奶平安果」；
# 「送平安果」不要求强制带参数（没 @人时会温柔提示用法）
_SEND_APPLE_EXPLICIT = re.compile(
    r"(?:^|[\s，,：:])(?:送个|送一颗|送一个|送|发个|发一颗|发|寄个|寄一颗|寄)\s*(?:赛博)?平安果"
    r"(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_CYBER_APPLE_PREFIX = re.compile(
    r"(?:^|[\s，,：:])赛博平安果(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_MENTION_PLACEHOLDER = re.compile(r"[@＠]_user_\d+")
_AT_TAG = re.compile(r"<at\b[^>]*>.*?</at>", flags=re.IGNORECASE | re.DOTALL)
_INVISIBLE_CHARS = re.compile(r"[\u200b-\u200f\u2060\ufeff]")


def _strip_all_mentions(
    text: str,
    all_mentions: tuple[MentionRef, ...],
    *,
    mentioned_bot: bool = False,
) -> str:
    cleaned = _INVISIBLE_CHARS.sub("", text)
    cleaned = _AT_TAG.sub(" ", cleaned)
    cleaned = _MENTION_PLACEHOLDER.sub(" ", cleaned)
    if mentioned_bot:
        cleaned = re.sub(
            r"[@＠]?我是奶龙(?:\s+naiva)?",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
    names = sorted(
        (m.name.strip() for m in all_mentions if m.name and m.name.strip()),
        key=len,
        reverse=True,
    )
    for name in names:
        cleaned = cleaned.replace(f"@{name}", " ").replace(f"＠{name}", " ")
    for m in all_mentions:
        if m.is_bot and m.name:
            cleaned = cleaned.replace(m.name, " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if mentioned_bot:
        cleaned = re.sub(r"^naiva\b[\s，,：:]*", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned


def parse_christmas_command(context: MessageContext) -> ChristmasEventRequest | None:
    if context.content_type not in {"text", "post"}:
        return None
    if not (context.mentioned_bot or context.chat_type == "p2p"):
        return None
    text = _strip_all_mentions(
        context.text,
        context.mentions,
        mentioned_bot=context.mentioned_bot,
    )
    if not text:
        return None

    # 1. 榜单 / 我的平安果 / 活动总览（精确匹配优先）
    if _APPLE_LEADERBOARD_EXACT.fullmatch(text):
        return ChristmasEventRequest(action="apple_leaderboard")
    if _MY_APPLES_EXACT.fullmatch(text):
        # 单独发「平安果」时视作活动总览，发「我的平安果」视作查看背包
        if "我的" in text or "记录" in text or "背包" in text:
            return ChristmasEventRequest(action="my_apples")
        if text == "赛博平安果":
            return ChristmasEventRequest(action="hub")
        return None
    if _HUB_EXACT.fullmatch(text):
        return ChristmasEventRequest(action="hub")

    # 2. 拆圣诞袜
    if _OPEN_STOCKING_EXACT.fullmatch(text):
        return ChristmasEventRequest(action="open_stocking")

    # 3. 咬平安果 [apple_id]
    bite_match = _BITE_APPLE_PREFIX.fullmatch(text)
    if bite_match:
        return ChristmasEventRequest(
            action="bite_apple",
            apple_id=(bite_match.group(1) or "").strip(),
        )

    # 4. 挂圣诞袜 [愿望]
    hang_match = _HANG_STOCKING_PREFIX.fullmatch(text)
    if hang_match:
        wish = (hang_match.group(1) or "").strip()
        # 裸词「圣诞袜」没带愿望时展示圣诞树总览；明确说「挂圣诞袜」或带愿望则执行挂袜子
        if text == "圣诞袜" and not wish:
            return ChristmasEventRequest(action="hub")
        return ChristmasEventRequest(action="hang_stocking", text_arg=wish)

    # 5. 送平安果 @群友 [祝福语] / 赛博平安果 @群友 [祝福语]
    send_match = _SEND_APPLE_EXPLICIT.search(text) or _CYBER_APPLE_PREFIX.search(text)
    if send_match:
        targets = tuple(
            m
            for m in target_mentions(context)
            if not (m.name and m.name.strip().startswith("我是奶龙"))
        )
        target = targets[0] if targets else None
        blessing = re.sub(r"^[：:，,\s]+", "", (send_match.group(1) or "").strip()).strip()
        return ChristmasEventRequest(
            action="send_apple",
            target=target,
            text_arg=blessing,
        )

    if "平安果" in context.text or "圣诞" in context.text:
        LOGGER.info(
            "Christmas parse miss: raw=%r cleaned=%r mentions=%r",
            context.text,
            text,
            [(m.name, m.is_bot) for m in context.mentions],
        )
    return None


class ChristmasEventFeature:
    """奶家圣诞特别篇主功能处理器。"""

    name = "christmas_event"
    priority = 11_050
    workload = Workload.INLINE

    def __init__(self, handle_event: HandleChristmasEvent) -> None:
        self.handle_event = handle_event

    def matches(self, context: MessageContext) -> bool:
        return parse_christmas_command(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = parse_christmas_command(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_event(context, request)
