from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ...domain.milk_plan import (
    DEFAULT_RED_PACKET_COUNT,
    DEFAULT_RED_PACKET_UNITS,
    DEFAULT_TOPUP_UNITS,
    MAX_RED_PACKET_COUNT,
    MAX_TOPUP_UNITS,
    MIN_TOPUP_UNITS,
)
from ..context import MentionRef, MessageContext, target_mentions
from ..response import ResponsePlan
from .base import Workload

MilkPlanAction = Literal[
    "usage",
    "quote",
    "paid",
    "leaderboard",
    "red_packet",
    "shop",
    "heist",
    "buy_blind_box",
    "buy_rename",
    "megaphone",
    "scratch",
    "bomb",
    "buy_shield",
    "curse",
    "clear_curse",
    "showcase_3d",
]
HandleMilkPlan = Callable[[MessageContext, "MilkPlanRequest"], Awaitable[ResponsePlan]]


@dataclass(frozen=True)
class MilkPlanRequest:
    action: MilkPlanAction
    units: int = DEFAULT_TOPUP_UNITS
    count: int = DEFAULT_RED_PACKET_COUNT
    reason: str = ""
    target: MentionRef | None = None
    voice: str = "nailong"


_SHOP_EXACT = re.compile(
    r"^(?:逛|进|打开|看看|查看)?\s*(?:/?shop|奶店|奶家小卖部|小卖部|奶家商店|商店|奶币商店)"
    r"(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)
_SCRATCH_EXACT = re.compile(
    r"^(?:来一张|玩一把|买一张|买)?\s*(?:暴击刮刮乐|奶龙刮刮乐|刮刮乐|刮一张)$",
    flags=re.IGNORECASE,
)
_BOMB_EXACT = re.compile(
    r"^(?:丢个|扔个|放个|丢|扔|来个)?\s*(?:鸡腿传球炸弹|传球炸弹|鸡腿炸弹|定时炸弹|炸弹)$",
    flags=re.IGNORECASE,
)
_SHIELD_EXACT = re.compile(
    r"^(?:买|购买|装备|来一件)?\s*(?:奶蛙反伤甲|反伤甲|奶蛙保镖|保镖卡)$",
    flags=re.IGNORECASE,
)
_CURSE_PREFIX = re.compile(
    r"^(?:赐黑称|贴黑称|黑称卡|黑称)(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_CLEAR_CURSE_EXACT = re.compile(
    r"^(?:买|用)?\s*(?:洗白卡|洗白|撕黑称|去黑称)$",
    flags=re.IGNORECASE,
)
_BUY_BLIND_BOX_EXACT = re.compile(
    r"^(?:买|购买|来一张|来个)\s*(?:盲盒加抽券|盲盒券|加抽券)$",
    flags=re.IGNORECASE,
)
_BUY_RENAME_EXACT = re.compile(
    r"^(?:买|购买|来一张|来个)\s*(?:免冷却改名卡|改名卡|奶名改名卡)$",
    flags=re.IGNORECASE,
)
_HEIST_PREFIX = re.compile(
    r"^(?:鸡腿打劫|打劫|抢劫|偷鸡腿|顺奶币)(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_MEGAPHONE_PREFIX = re.compile(
    r"^(奶蛙)?(?:大喇叭|喊话|奶龙喊话|广播)(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_SHOWCASE_3D_PREFIX = re.compile(
    r"^(?:看看|看下|打开|看|盘|逛)?\s*(?:3d手办|3d模型|3d展柜|手办展柜|3d奶龙|3d奶蛙|3d|手办)"
    r"(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)


_RED_PACKET_PREFIX = re.compile(
    r"^(?:发个|发一个|发)?\s*(?:奶币红包|奶力红包|拼手气红包|发红包|红包)"
    r"(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)


_LEADERBOARD_EXACT = re.compile(
    r"^(?:看看|查下|查一下|查看)?(?:本群|群里)?\s*"
    r"(?:奶币榜|奶力榜|算力榜|奶币排行|奶力排行|奶力富豪榜|奶币富豪榜|富豪榜|投喂榜)"
    r"(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)
_USAGE_EXACT = re.compile(
    r"^(?:帮我|给我|看下|看看|查一下|查下|查询)?(?:我的|他的|她的|TA的|一下)?\s*"
    r"(?:/?plan-usage|/?milk-usage|/?奶力|奶龙额度|奶力额度|查额度|查奶力|奶力余量|"
    r"算力余量|奶龙算力|奶力|额度|余量|还有多少奶力|剩多少奶力|多少奶力)"
    r"(?:\s*[?？!！]*)?$",
    flags=re.IGNORECASE,
)
_QUOTE_PREFIX = re.compile(
    r"^(?:给|向|找|帮)?\s*"
    r"(?:/?plan-quote|/?milk-quote|/?pay|奶龙收款|奶力收款|收奶币|收款|奶龙投币|投币|"
    r"求投喂|投喂|奶龙爆米|爆米|要鸡腿|乞讨)(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_PAID_PREFIX = re.compile(
    r"^(?:/?milk-paid|奶龙到账|奶力到账|投喂成功|假装已打款|已打款|打款成功)"
    r"(?:(?:\s+|[：:]\s*)(.*))?$",
    flags=re.IGNORECASE | re.DOTALL,
)
_ANY_AMOUNT = re.compile(
    r"(?:^|\s)(?:\$|￥|¥)?(\d{1,5})(?:\s*(?:usd|u|奶币|鸡腿|元|块))?(?=\s|$)",
    flags=re.IGNORECASE,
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
    names = sorted(
        (m.name.strip() for m in all_mentions if m.name and m.name.strip()),
        key=len,
        reverse=True,
    )
    for name in names:
        cleaned = cleaned.replace(f"@{name}", " ").replace(f"＠{name}", " ")
        # 飞书客户端有时只留机器人名不含 @，按 bot mention 兜底清理。
    for m in all_mentions:
        if m.is_bot and m.name:
            cleaned = cleaned.replace(m.name, " ")
    if mentioned_bot:
        cleaned = re.sub(
            r"[@＠]?我是奶龙(?:\s+naiva)?",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_amount_and_reason(raw_rest: str) -> tuple[int, str]:
    rest = raw_rest.strip()
    if not rest:
        return DEFAULT_TOPUP_UNITS, ""
    match = _ANY_AMOUNT.search(rest)
    if match:
        units = max(MIN_TOPUP_UNITS, min(MAX_TOPUP_UNITS, int(match.group(1))))
        reason = (rest[: match.start()] + " " + rest[match.end() :]).strip()
        reason = re.sub(r"\s+", " ", reason)
        return units, reason
    return DEFAULT_TOPUP_UNITS, rest


def _extract_red_packet_params(raw_rest: str) -> tuple[int, int, str]:
    rest = raw_rest.strip()
    if not rest:
        return DEFAULT_RED_PACKET_UNITS, DEFAULT_RED_PACKET_COUNT, ""
    tokens = rest.split()
    units = DEFAULT_RED_PACKET_UNITS
    count = DEFAULT_RED_PACKET_COUNT
    idx = 0
    num_re = re.compile(
        r"^(?:\$|￥|¥)?(\d{1,5})(?:usd|u|奶币|鸡腿|元|块|个|份)?$",
        flags=re.IGNORECASE,
    )
    if idx < len(tokens):
        m1 = num_re.fullmatch(tokens[idx])
        if m1:
            units = max(MIN_TOPUP_UNITS, min(MAX_TOPUP_UNITS, int(m1.group(1))))
            idx += 1
            if idx < len(tokens):
                m2 = num_re.fullmatch(tokens[idx])
                if m2:
                    count = max(1, min(MAX_RED_PACKET_COUNT, int(m2.group(1))))
                    idx += 1
    blessing = " ".join(tokens[idx:]).strip()[:40]
    return units, count, blessing


def parse_milk_plan_request(
    text: str,
    *,
    mentions: tuple[MentionRef, ...] = (),
    all_mentions: tuple[MentionRef, ...] | None = None,
    mentioned_bot: bool = False,
) -> MilkPlanRequest | None:
    strip_pool = all_mentions if all_mentions is not None else mentions
    cleaned = _strip_all_mentions(text, strip_pool, mentioned_bot=mentioned_bot)
    if not cleaned:
        return None
    target = mentions[0] if mentions else None

    if _SHOP_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="shop")

    showcase_match = _SHOWCASE_3D_PREFIX.fullmatch(cleaned)
    if showcase_match:
        return MilkPlanRequest(
            action="showcase_3d",
            reason=(showcase_match.group(1) or "").strip()[:30],
        )

    if _SCRATCH_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="scratch")

    if _BOMB_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="bomb")

    if _SHIELD_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="buy_shield")

    if _CLEAR_CURSE_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="clear_curse")

    curse_match = _CURSE_PREFIX.fullmatch(cleaned)
    if curse_match:
        return MilkPlanRequest(
            action="curse",
            reason=(curse_match.group(1) or "").strip()[:16],
            target=target,
        )

    if _BUY_BLIND_BOX_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="buy_blind_box")

    if _BUY_RENAME_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="buy_rename")

    heist_match = _HEIST_PREFIX.fullmatch(cleaned)
    if heist_match:
        return MilkPlanRequest(
            action="heist",
            reason=(heist_match.group(1) or "").strip()[:30],
            target=target,
        )

    mega_match = _MEGAPHONE_PREFIX.fullmatch(cleaned)
    if mega_match:
        voice = "naiwa" if mega_match.group(1) else "nailong"
        return MilkPlanRequest(
            action="megaphone",
            reason=(mega_match.group(2) or "").strip()[:60],
            voice=voice,
        )

    if _LEADERBOARD_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="leaderboard")

    rp_match = _RED_PACKET_PREFIX.fullmatch(cleaned)
    if rp_match:
        units, count, blessing = _extract_red_packet_params(rp_match.group(1) or "")
        return MilkPlanRequest(
            action="red_packet",
            units=units,
            count=count,
            reason=blessing,
        )

    if _USAGE_EXACT.fullmatch(cleaned):
        return MilkPlanRequest(action="usage", target=target)

    quote_match = _QUOTE_PREFIX.fullmatch(cleaned)
    if quote_match:
        units, reason = _extract_amount_and_reason(quote_match.group(1) or "")
        return MilkPlanRequest(
            action="quote",
            units=units,
            reason=reason[:40],
            target=target,
        )

    paid_match = _PAID_PREFIX.fullmatch(cleaned)
    if paid_match:
        units, reason = _extract_amount_and_reason(paid_match.group(1) or "")
        return MilkPlanRequest(
            action="paid",
            units=units,
            reason=reason[:40],
            target=target,
        )

    return None


class MilkPlanFeature:
    name = "milk_plan"
    priority = 9_832
    workload = Workload.INLINE

    def __init__(self, handle_milk_plan: HandleMilkPlan) -> None:
        self.handle_milk_plan = handle_milk_plan

    def _request_for(self, context: MessageContext) -> MilkPlanRequest | None:
        if context.content_type not in {"text", "post"}:
            return None
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_milk_plan_request(
            context.text,
            mentions=target_mentions(context),
            all_mentions=context.mentions,
            mentioned_bot=context.mentioned_bot,
        )

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_milk_plan(context, request)
