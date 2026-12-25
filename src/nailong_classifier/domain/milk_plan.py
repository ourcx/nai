from __future__ import annotations

import calendar
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

MILK_PLAN_PAY_ACTION = "milk_plan_mock_pay"
MILK_PLAN_QUICK_QUOTE_ACTION = "milk_plan_quick_quote"
MILK_RED_PACKET_CLAIM_ACTION = "milk_red_packet_claim"
MILK_PLAN_QR_PLACEHOLDER = "__MILK_PLAN_QR_IMG_KEY__"

DEFAULT_RED_PACKET_UNITS = 20
DEFAULT_RED_PACKET_COUNT = 5
MAX_RED_PACKET_COUNT = 20

_RED_PACKET_WORST_ROASTS = (
    "{worst} 只抢到 ${amount}，这手气连半根鸡腿骨头都买不起，建议立刻去抽张奶签改命！",
    "笑死，{worst} 抢了个 ${amount}，本龙掉地上的面包渣都比你多！",
    "{worst} 喜提全场最低 ${amount}，荣获今日非酋安慰鸡腿（仅精神发放）！",
    "{worst} 拿了 ${amount} 就别愣着了，快向今日吸奶王 {best} 鞠躬要饭吧！",
    "全场静默三秒——{worst} 拼尽全力抢到了 ${amount}，这运气属于是奶力绝缘体了！",
)

# 与 LML Agent Plan 95% 补贴口径对齐：10 奶币原价 ¥67.10，补贴 95% 后个人实付 ¥3.36。
ORIGINAL_RATE_CNY_PER_UNIT = 6.71
SUBSIDY_RATIO = 0.95
DEFAULT_TOPUP_UNITS = 10
MIN_TOPUP_UNITS = 1
MAX_TOPUP_UNITS = 9999

_BASE_QUOTA_POOL = (
    512.00,
    677.42,
    806.45,
    888.88,
    999.00,
    1024.00,
)

_USAGE_TAGLINES = (
    "奶力有限，需求排期请投鸡腿",
    "再不投喂鸡腿，本龙就要开始胡言乱语了",
    "算力可以不够，但奶龙的鸡腿不能断供",
    "奶力全靠鸡腿续命，加急需求请扫码爆米",
    "本卡片纯属奶家整活，扫码有彩蛋，投喂不扣真钱",
)

_PAID_TEMPLATES = (
    "收到 {payer} 打款 ¥{cny}（{units} 奶币已入账），本龙啃完鸡腿这就安排！",
    "感谢金主 {payer} 投喂 ¥{cny}（{units} 奶币），{beneficiary} 的奶力瞬间满血复活！",
    "{payer} 豪掷 ¥{cny} 续上 {units} 奶币，今日鸡腿管够，需求马上排第一！",
)


@dataclass(frozen=True)
class MilkPlanQuota:
    owner_name: str
    total_units: float
    used_units: float
    remaining_units: float
    remaining_pct: float
    used_pct: float
    booster_remaining: float
    booster_total: float
    booster_count: int
    reset_days: int
    status_label: str
    level: str  # "healthy" | "warning" | "error"
    tagline: str


@dataclass(frozen=True)
class MilkPlanQuote:
    beneficiary: str
    units: int
    original_cny: float
    subsidy_cny: float
    member_cny: float
    subsidy_pct: int
    reason: str
    order_id: str
    expires_clock: str


def _escape_md(text: object) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _money2(value: float) -> str:
    return f"{value:.2f}"


def _progress_bar_md(ratio: float, color: str = "blue", segments: int = 18) -> str:
    safe = max(0.0, min(1.0, ratio))
    filled = round(safe * segments)
    empty = max(0, segments - filled)
    if filled <= 0:
        return f"<font color='{color}'>●</font><font color='grey-300'>{'━' * segments}</font>"
    if empty <= 0:
        return f"<font color='{color}'>{'━' * segments}</font>"
    return f"<font color='{color}'>{'━' * filled}</font><font color='grey-300'>{'━' * empty}</font>"


def _usage_palette(level: str) -> dict[str, str]:
    if level == "error":
        return {
            "tag_color": "red",
            "accent": "red",
            "title_color": "red-700",
            "bg": "red-50",
            "pill_color": "red",
        }
    if level == "warning":
        return {
            "tag_color": "orange",
            "accent": "orange",
            "title_color": "orange-700",
            "bg": "orange-50",
            "pill_color": "orange",
        }
    return {
        "tag_color": "turquoise",
        "accent": "blue",
        "title_color": "blue-700",
        "bg": "blue-50",
        "pill_color": "wathet",
    }


def _digest_int(seed: str, salt: str) -> int:
    raw = hashlib.sha256(f"{seed}:{salt}".encode()).digest()
    return int.from_bytes(raw[:8], "big")


def format_activity_breakdown(
    *,
    monthly_milk_images: int = 0,
    monthly_fortunes: int = 0,
    guess_wins: int = 0,
    brawl_wins: int = 0,
    collection_count: int = 0,
) -> str:
    """将真实活跃度来源拼成简明结算说明。"""
    parts = ["保底 $50"]
    if monthly_milk_images > 0:
        parts.append(f"本月奶图 {monthly_milk_images} 张")
    if monthly_fortunes > 0:
        parts.append(f"奶签 {monthly_fortunes} 次")
    if guess_wins > 0:
        parts.append(f"猜图 {guess_wins} 胜")
    if brawl_wins > 0:
        parts.append(f"乱斗 {brawl_wins} 胜")
    if collection_count > 0:
        parts.append(f"图鉴 {collection_count} 个")
    if len(parts) == 1:
        return "活跃结算：保底 $50（发奶图/抽奶签/猜图/收集图鉴可涨额度）"
    return "活跃结算：" + " + ".join(parts)


def build_milk_plan_quota_from_wallet(
    *,
    owner_name: str,
    base_quota_cents: int,
    base_spent_cents: int,
    booster_total_cents: int,
    booster_spent_cents: int,
    booster_count: int,
    monthly_milk_images: int = 0,
    monthly_fortunes: int = 0,
    guess_wins: int = 0,
    brawl_wins: int = 0,
    collection_count: int = 0,
    now: datetime | None = None,
) -> MilkPlanQuota:
    """由持久化钱包和真实活跃度精确构造奶力余量。"""
    current = now or datetime.now()
    total_units = round(max(0, base_quota_cents) / 100.0, 2)
    used_units = round(min(max(0, base_spent_cents), max(0, base_quota_cents)) / 100.0, 2)
    remaining_units = round(max(0.0, total_units - used_units), 2)
    used_pct = round((used_units / total_units) * 100.0, 1) if total_units else 0.0
    remaining_pct = round(max(0.0, 100.0 - used_pct), 1)

    booster_total = round(max(0, booster_total_cents) / 100.0, 2)
    booster_remaining = round(
        max(0, booster_total_cents - max(0, booster_spent_cents)) / 100.0,
        2,
    )

    days_in_month = calendar.monthrange(current.year, current.month)[1]
    reset_days = max(1, days_in_month - current.day + 1)

    if remaining_pct <= 15.0:
        status_label, level = "鸡腿见底", "error"
    elif remaining_pct <= 40.0:
        status_label, level = "奶力告急", "warning"
    elif remaining_pct >= 99.9:
        status_label, level = "满格暴走", "healthy"
    else:
        status_label, level = "奶力充裕", "healthy"

    tagline = format_activity_breakdown(
        monthly_milk_images=monthly_milk_images,
        monthly_fortunes=monthly_fortunes,
        guess_wins=guess_wins,
        brawl_wins=brawl_wins,
        collection_count=collection_count,
    )
    return MilkPlanQuota(
        owner_name=owner_name.strip() or "奶家人",
        total_units=total_units,
        used_units=used_units,
        remaining_units=remaining_units,
        remaining_pct=remaining_pct,
        used_pct=used_pct,
        booster_remaining=booster_remaining,
        booster_total=booster_total,
        booster_count=max(0, booster_count),
        reset_days=reset_days,
        status_label=status_label,
        level=level,
        tagline=tagline,
    )


def build_milk_plan_quota(
    owner_key: str,
    owner_name: str,
    *,
    now: datetime | None = None,
    extra_booster_units: float = 0.0,
    extra_booster_count: int = 0,
) -> MilkPlanQuota:
    """按用户和日期生成稳定的奶力余量数据。"""
    current = now or datetime.now()
    day_seed = f"{owner_key}:{current.strftime('%Y-%m-%d')}"
    total_units = _BASE_QUOTA_POOL[_digest_int(day_seed, "total") % len(_BASE_QUOTA_POOL)]

    # 生成 0% ~ 98% 的已用比例，保留少量满血和告急彩蛋。
    bucket = _digest_int(day_seed, "bucket") % 20
    if bucket == 0:
        used_ratio = 0.0
    elif bucket <= 3:
        used_ratio = 0.86 + (_digest_int(day_seed, "fine") % 13) / 100.0
    elif bucket <= 7:
        used_ratio = 0.55 + (_digest_int(day_seed, "fine") % 28) / 100.0
    else:
        used_ratio = 0.05 + (_digest_int(day_seed, "fine") % 48) / 100.0

    used_units = round(total_units * used_ratio, 2)
    remaining_units = round(max(0.0, total_units - used_units), 2)
    used_pct = round((used_units / total_units) * 100.0, 1) if total_units else 0.0
    remaining_pct = round(max(0.0, 100.0 - used_pct), 1)

    base_packs = _digest_int(day_seed, "booster") % 3
    base_booster_total = float(base_packs * 10)
    booster_count = base_packs + max(0, extra_booster_count)
    booster_total = round(base_booster_total + max(0.0, extra_booster_units), 2)
    booster_remaining = booster_total

    days_in_month = calendar.monthrange(current.year, current.month)[1]
    reset_days = max(1, days_in_month - current.day + 1)

    if remaining_pct <= 15.0:
        status_label, level = "鸡腿见底", "error"
    elif remaining_pct <= 40.0:
        status_label, level = "奶力告急", "warning"
    elif remaining_pct >= 99.9:
        status_label, level = "满格暴走", "healthy"
    else:
        status_label, level = "奶力充裕", "healthy"

    tagline = _USAGE_TAGLINES[_digest_int(day_seed, "tagline") % len(_USAGE_TAGLINES)]
    return MilkPlanQuota(
        owner_name=owner_name.strip() or "奶家人",
        total_units=total_units,
        used_units=used_units,
        remaining_units=remaining_units,
        remaining_pct=remaining_pct,
        used_pct=used_pct,
        booster_remaining=booster_remaining,
        booster_total=booster_total,
        booster_count=booster_count,
        reset_days=reset_days,
        status_label=status_label,
        level=level,
        tagline=tagline,
    )


def calculate_milk_plan_quote(
    beneficiary: str,
    *,
    units: int = DEFAULT_TOPUP_UNITS,
    reason: str = "",
    now: datetime | None = None,
) -> MilkPlanQuote:
    """按 95% 奶家补贴口径计算娱乐收款报价。"""
    current = now or datetime.now()
    clamped_units = max(MIN_TOPUP_UNITS, min(MAX_TOPUP_UNITS, int(units)))
    original_cny = round(clamped_units * ORIGINAL_RATE_CNY_PER_UNIT, 2)
    member_cny = round(original_cny * (1.0 - SUBSIDY_RATIO), 2)
    subsidy_cny = round(original_cny - member_cny, 2)
    expires_clock = (current + timedelta(minutes=15)).strftime("%H:%M")
    order_suffix = _digest_int(
        f"{beneficiary}:{clamped_units}:{reason}:{current.isoformat()}", "order"
    ) % 10_000
    order_id = f"NL-{current.strftime('%m%d')}-{order_suffix:04d}"
    return MilkPlanQuote(
        beneficiary=beneficiary.strip() or "奶龙",
        units=clamped_units,
        original_cny=original_cny,
        subsidy_cny=subsidy_cny,
        member_cny=member_cny,
        subsidy_pct=int(round(SUBSIDY_RATIO * 100)),
        reason=reason.strip(),
        order_id=order_id,
        expires_clock=expires_clock,
    )


def build_milk_plan_usage_card(
    quota: MilkPlanQuota,
    *,
    now: datetime | None = None,
    owner_id: str = "",
    include_quote_button: bool = True,
) -> dict[str, Any]:
    """复刻 LML Agent Plan 算力余量 Card 2.0（奶龙版）。"""
    current = now or datetime.now()
    pal = _usage_palette(quota.level)
    time_text = current.strftime("%m/%d %H:%M")
    title_text = f"{quota.owner_name}的奶力余量"
    rem_pill = (
        f"剩余 {int(round(quota.remaining_pct))}%"
        if quota.remaining_pct in (0.0, 100.0)
        else f"剩余 {quota.remaining_pct:.1f}%"
    )
    used_ratio = (quota.used_units / quota.total_units) if quota.total_units else 0.0

    if quota.booster_count > 0:
        booster_right = (
            f"**<font color='blue'>${_money2(quota.booster_remaining)}</font>** "
            f"<font color='grey'>/ ${_money2(quota.booster_total)} "
            f"({quota.booster_count} 个鸡腿包)</font>"
        )
    else:
        booster_right = "<font color='grey'>暂无鸡腿加量包</font>"

    summary = f"{title_text}：剩余 ${_money2(quota.remaining_units)}（{quota.status_label}）"
    elements: list[dict[str, Any]] = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px 0px 4px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                f"<text_tag color='{pal['tag_color']}'>"
                                f"{_escape_md(quota.status_label)}</text_tag> "
                                f"**{_escape_md(title_text)}**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "icon": {
                                "tag": "standard_icon",
                                "token": "time_outlined",
                                "color": "grey",
                            },
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>{time_text} · 奶力 Plan · "
                                f"{quota.reset_days} 天后刷新</font>"
                            ),
                        },
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": pal["bg"],
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "8px",
                    "elements": [
                        {
                            "tag": "column_set",
                            "flex_mode": "none",
                            "horizontal_spacing": "8px",
                            "columns": [
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 1,
                                    "vertical_align": "center",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "icon": {
                                                "tag": "standard_icon",
                                                "token": "insert-chart_outlined",
                                                "color": pal["accent"],
                                            },
                                            "content": (
                                                f"**<font color='{pal['title_color']}'>"
                                                "月度基础奶力</font>**"
                                            ),
                                        }
                                    ],
                                },
                                {
                                    "tag": "column",
                                    "width": "auto",
                                    "vertical_align": "center",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "text_align": "right",
                                            "text_size": "caption",
                                            "content": (
                                                f"<text_tag color='{pal['pill_color']}'>"
                                                f"{rem_pill}</text_tag>"
                                            ),
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "tag": "column_set",
                            "flex_mode": "none",
                            "horizontal_spacing": "8px",
                            "columns": [
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 3,
                                    "vertical_align": "bottom",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "text_size": "metric",
                                            "content": (
                                                f"**<font color='{pal['accent']}'>"
                                                f"${_money2(quota.remaining_units)}</font>**"
                                            ),
                                        }
                                    ],
                                },
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 2,
                                    "vertical_align": "bottom",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "text_align": "right",
                                            "text_size": "caption",
                                            "content": (
                                                "<font color='grey'>总奶力 "
                                                f"${_money2(quota.total_units)}</font>"
                                            ),
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "tag": "column_set",
                            "flex_mode": "none",
                            "horizontal_spacing": "8px",
                            "columns": [
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 3,
                                    "vertical_align": "center",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "text_size": "caption",
                                            "content": _progress_bar_md(used_ratio, pal["accent"]),
                                        }
                                    ],
                                },
                                {
                                    "tag": "column",
                                    "width": "auto",
                                    "vertical_align": "center",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "text_align": "right",
                                            "text_size": "caption",
                                            "content": (
                                                "<font color='grey'>已用 "
                                                f"${_money2(quota.used_units)} "
                                                f"· {quota.used_pct:.1f}%</font>"
                                            ),
                                        }
                                    ],
                                },
                            ],
                        },
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 14px 10px 14px",
                    "elements": [
                        {
                            "tag": "column_set",
                            "flex_mode": "none",
                            "horizontal_spacing": "8px",
                            "columns": [
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 1,
                                    "vertical_align": "center",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "icon": {
                                                "tag": "standard_icon",
                                                "token": "wallet_outlined",
                                                "color": pal["accent"],
                                            },
                                            "content": "**鸡腿加量包**",
                                        }
                                    ],
                                },
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 2,
                                    "vertical_align": "center",
                                    "elements": [
                                        {
                                            "tag": "markdown",
                                            "text_align": "right",
                                            "content": booster_right,
                                        }
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 16px 14px 16px",
                    "vertical_spacing": "8px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "icon": {
                                "tag": "standard_icon",
                                "token": "info_outlined",
                                "color": "grey",
                            },
                            "text_size": "caption",
                            "content": f"<font color='grey'>{_escape_md(quota.tagline)}</font>",
                        },
                        *(
                            [
                                {
                                    "tag": "button",
                                    "type": "primary",
                                    "width": "fill",
                                    "text": {
                                        "tag": "plain_text",
                                        "content": "发起 10 奶币收款（奶家补贴 95%）",
                                    },
                                    "behaviors": [
                                        {
                                            "type": "callback",
                                            "value": {
                                                "action": MILK_PLAN_QUICK_QUOTE_ACTION,
                                                "beneficiary": quota.owner_name,
                                                "beneficiary_id": owner_id,
                                                "units": DEFAULT_TOPUP_UNITS,
                                            },
                                        }
                                    ],
                                }
                            ]
                            if include_quote_button
                            else []
                        ),
                    ],
                }
            ],
        },
    ]

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {
                "text_size": {
                    "title": {"default": "heading-3", "pc": "heading-3", "mobile": "heading-4"},
                    "metric": {"default": "heading-0", "pc": "heading-0", "mobile": "heading-1"},
                    "caption": {"default": "notation", "pc": "notation", "mobile": "notation"},
                }
            },
        },
        "body": {
            "direction": "vertical",
            "padding": "0px",
            "vertical_spacing": "0px",
            "elements": elements,
        },
    }


def build_milk_plan_quote_card(
    quote: MilkPlanQuote,
    *,
    qr_img_key: str | None = None,
    include_pay_button: bool = True,
) -> dict[str, Any]:
    """复刻 LML Agent Plan 95% 补贴收款卡 Card 2.0（奶龙整活版）。"""
    title_text = f"{quote.beneficiary}向你收奶币"
    tag_label = f"奶家补贴 {quote.subsidy_pct}%"
    summary = (
        f"{title_text}：${quote.units} 奶币仅需个人实付 ¥{_money2(quote.member_cny)}"
        f"（{tag_label}）"
    )

    fields: list[dict[str, Any]] = [
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": f"<font color='grey'>充值奶力</font>\n**${_money2(quote.units)} 奶币**",
            },
        },
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": f"<font color='grey'>受益人</font>\n**{_escape_md(quote.beneficiary)}**",
            },
        },
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": (
                    f"<font color='grey'>奶家补贴</font>\n"
                    f"**¥{_money2(quote.subsidy_cny)}（{quote.subsidy_pct}%）**"
                ),
            },
        },
    ]
    if quote.reason:
        fields.append(
            {
                "is_short": True,
                "text": {
                    "tag": "lark_md",
                    "content": f"<font color='grey'>备注事由</font>\n{_escape_md(quote.reason)}",
                },
            }
        )
    else:
        fields.append(
            {
                "is_short": True,
                "text": {
                    "tag": "lark_md",
                    "content": f"<font color='grey'>有效期至</font>\n**{quote.expires_clock}**",
                },
            }
        )

    dock_elements: list[dict[str, Any]] = []
    if qr_img_key:
        dock_elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "horizontal_spacing": "0px",
                "columns": [
                    {"tag": "column", "width": "weighted", "weight": 1, "elements": []},
                    {
                        "tag": "column",
                        "width": "196px",
                        "background_style": "white",
                        "padding": "8px 8px 8px 8px",
                        "elements": [
                            {
                                "tag": "img",
                                "img_key": qr_img_key,
                                "alt": {"tag": "plain_text", "content": "奶力 Plan 官方整活收款码"},
                                "scale_type": "fit_horizontal",
                                "corner_radius": "4px",
                                "preview": True,
                            }
                        ],
                    },
                    {"tag": "column", "width": "weighted", "weight": 1, "elements": []},
                ],
            }
        )
    dock_elements.append(
        {
            "tag": "markdown",
            "text_align": "center",
            "text_size": "caption",
            "content": (
                f"<font color='grey'>有效期至 {quote.expires_clock} · 奶家整活码（不扣真钱）</font>"
            ),
        }
    )
    if include_pay_button:
        dock_elements.append(
            {
                "tag": "button",
                "type": "primary",
                "width": "fill",
                "text": {"tag": "plain_text", "content": "一键投喂鸡腿（假装已打款）"},
                "behaviors": [
                    {
                        "type": "callback",
                        "value": {
                            "action": MILK_PLAN_PAY_ACTION,
                            "beneficiary": quote.beneficiary,
                            "units": quote.units,
                            "member_cny": _money2(quote.member_cny),
                            "reason": quote.reason,
                            "order_id": quote.order_id,
                        },
                    }
                ],
            }
        )

    elements: list[dict[str, Any]] = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px 0px 4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                f"**{_escape_md(title_text)}**  "
                                f"<text_tag color='orange'>{_escape_md(tag_label)}</text_tag>"
                            ),
                        }
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "orange-50",
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": (
                                f"**<font color='orange'>¥{_money2(quote.member_cny)}</font>**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                "<font color='grey'>个人实付 · 原价 "
                                f"~~¥{_money2(quote.original_cny)}~~</font>  "
                                "<text_tag color='orange'>"
                                f"立省 ¥{_money2(quote.subsidy_cny)}</text_tag>"
                            ),
                        },
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 14px 10px 14px",
                    "elements": [{"tag": "div", "fields": fields}],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "14px 16px 14px 16px",
                    "vertical_spacing": "8px",
                    "elements": dock_elements,
                }
            ],
        },
    ]

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {
                "text_size": {
                    "title": {"default": "heading-3", "pc": "heading-3", "mobile": "heading-4"},
                    "metric": {"default": "heading-0", "pc": "heading-0", "mobile": "heading-1"},
                    "caption": {"default": "notation", "pc": "notation", "mobile": "notation"},
                }
            },
        },
        "body": {
            "direction": "vertical",
            "padding": "0px",
            "vertical_spacing": "0px",
            "elements": elements,
        },
    }


def build_milk_plan_paid_card(
    *,
    beneficiary: str,
    payer_name: str,
    units: int,
    member_cny: float,
    reason: str = "",
    order_id: str = "",
) -> dict[str, Any]:
    """复刻 LML Agent Plan 到账致谢卡 Card 2.0（奶龙整活版）。"""
    clean_beneficiary = beneficiary.strip() or "奶龙"
    clean_payer = payer_name.strip() or "神秘奶家人"
    amt_text = _money2(member_cny)
    units_text = _money2(float(units))
    clean_reason = reason.strip()

    template_idx = (
        _digest_int(f"{clean_beneficiary}:{clean_payer}:{order_id}:{units}", "paid")
        % len(_PAID_TEMPLATES)
    )
    thank_you = _PAID_TEMPLATES[template_idx].format(
        payer=clean_payer,
        beneficiary=clean_beneficiary,
        cny=amt_text,
        units=units,
    )
    summary = f"奶力已到账：收到 {clean_payer} 打款 ¥{amt_text}（{units} 奶币已入账）"

    fields: list[dict[str, Any]] = [
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": f"<font color='grey'>到账奶力</font>\n**${units_text} 奶币**",
            },
        },
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": f"<font color='grey'>受益人</font>\n**{_escape_md(clean_beneficiary)}**",
            },
        },
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": f"<font color='grey'>投喂金主</font>\n**{_escape_md(clean_payer)}**",
            },
        },
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": "<font color='grey'>状态</font>\n**<font color='green'>已到账</font>**",
            },
        },
    ]
    if clean_reason:
        fields.append(
            {
                "is_short": False,
                "text": {
                    "tag": "lark_md",
                    "content": f"<font color='grey'>备注事由</font>\n{_escape_md(clean_reason)}",
                },
            }
        )

    elements: list[dict[str, Any]] = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px 0px 4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                "**奶力已到账**  <text_tag color='green'>投喂成功</text_tag>"
                            ),
                        }
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "green-50",
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": f"**<font color='green'>¥{amt_text}</font>**",
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>实付到账</font>  "
                                f"<text_tag color='turquoise'>${units_text} 奶币已入账</text_tag>"
                            ),
                        },
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 14px 10px 14px",
                    "elements": [{"tag": "div", "fields": fields}],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 16px 12px 16px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "icon": {
                                "tag": "standard_icon",
                                "token": "done_outlined",
                                "color": "green",
                            },
                            "content": _escape_md(thank_you),
                        }
                    ],
                }
            ],
        },
    ]

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {
                "text_size": {
                    "title": {"default": "heading-3", "pc": "heading-3", "mobile": "heading-4"},
                    "metric": {"default": "heading-0", "pc": "heading-0", "mobile": "heading-1"},
                    "caption": {"default": "notation", "pc": "notation", "mobile": "notation"},
                }
            },
        },
        "body": {
            "direction": "vertical",
            "padding": "0px",
            "vertical_spacing": "0px",
            "elements": elements,
        },
    }


def build_milk_plan_leaderboard_card(
    entries: list[tuple[str, float, float, int]],
    *,
    monthly_volume: float = 0.0,
    monthly_tx_count: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """构建本群奶力/奶币排行榜 Card 2.0。

    entries: list of (display_name, total_available_units, booster_total_units, booster_count)
    """
    current = now or datetime.now()
    month_text = current.strftime("%Y年%m月")
    medals = ("🥇", "🥈", "🥉")
    lines: list[str] = []
    for idx, (name, avail, booster, packs) in enumerate(entries, start=1):
        prefix = medals[idx - 1] if idx <= 3 else f"`{idx:02d}`"
        boost_txt = (
            f" · 获投喂 **${_money2(booster)}** ({packs}笔)"
            if packs > 0
            else ""
        )
        lines.append(
            f"{prefix} **{_escape_md(name)}** — "
            f"**<font color='blue'>${_money2(avail)}</font>**{boost_txt}"
        )
    empty_hint = "<font color='grey'>本群还没有奶力账本记录，先发一句「查奶力」开户吧。</font>"
    body_md = "\n".join(lines) if lines else empty_hint
    summary = f"{month_text}奶力富豪榜（本月投喂流水 ${_money2(monthly_volume)}）"

    elements: list[dict[str, Any]] = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px 0px 4px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                "<text_tag color='turquoise'>真实结算</text_tag> "
                                "**本群奶力富豪榜**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "icon": {
                                "tag": "standard_icon",
                                "token": "time_outlined",
                                "color": "grey",
                            },
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>{month_text} · 奶力 Plan 账本 · "
                                f"本月投喂 {monthly_tx_count} 笔"
                                f"（${_money2(monthly_volume)}）</font>"
                            ),
                        },
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "blue-50",
                    "padding": "12px 14px 12px 14px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "content": body_md,
                        }
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 16px 12px 16px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "icon": {
                                "tag": "standard_icon",
                                "token": "info_outlined",
                                "color": "grey",
                            },
                            "text_size": "caption",
                            "content": (
                                "<font color='grey'>总额度按本月发奶图、抽奶签、猜图、"
                                "乱斗与图鉴活跃度实时结算，投喂真实扣款记账</font>"
                            ),
                        }
                    ],
                }
            ],
        },
    ]

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {
                "text_size": {
                    "title": {"default": "heading-3", "pc": "heading-3", "mobile": "heading-4"},
                    "metric": {"default": "heading-0", "pc": "heading-0", "mobile": "heading-1"},
                    "caption": {"default": "notation", "pc": "notation", "mobile": "notation"},
                }
            },
        },
        "body": {
            "direction": "vertical",
            "padding": "0px",
            "vertical_spacing": "0px",
            "elements": elements,
        },
    }


def format_milk_plan_leaderboard_text(
    entries: list[tuple[str, float, float, int]],
    *,
    monthly_volume: float = 0.0,
    monthly_tx_count: int = 0,
) -> str:
    if not entries:
        return "本群还没有奶力账本记录，先发一句「查奶力」开户吧。"
    lines = [
        f"【本群奶力富豪榜】本月投喂 {monthly_tx_count} 笔（${_money2(monthly_volume)} 奶币）"
    ]
    for idx, (name, avail, booster, packs) in enumerate(entries, start=1):
        extra = f"（获投喂 ${_money2(booster)} / {packs}笔）" if packs > 0 else ""
        lines.append(f"{idx}. {name}：${_money2(avail)} 奶币{extra}")
    return "\n".join(lines)


def pick_red_packet_worst_roast(
    *,
    packet_id: str,
    best_name: str,
    worst_name: str,
    worst_cents: int,
) -> str:
    idx = _digest_int(f"{packet_id}:{worst_name}:{worst_cents}", "rp_roast") % len(
        _RED_PACKET_WORST_ROASTS
    )
    return _RED_PACKET_WORST_ROASTS[idx].format(
        best=best_name,
        worst=worst_name,
        amount=_money2(worst_cents / 100.0),
    )


def build_milk_red_packet_card(
    *,
    packet_id: str,
    sender_name: str,
    total_cents: int,
    remaining_cents: int,
    total_count: int,
    claimed_count: int,
    blessing: str = "",
    status: str = "open",
    claims: tuple[tuple[str, str, int], ...] = (),
) -> dict[str, Any]:
    """构建拼手气奶币红包 Card 2.0。

    claims: tuple of (claimer_hash, claimer_name, amount_cents)
    """
    is_finished = status == "finished" or claimed_count >= total_count
    total_text = _money2(total_cents / 100.0)
    clean_sender = sender_name.strip() or "神秘奶家人"
    clean_blessing = blessing.strip() or "恭喜发财，鸡腿拿来"
    tag_color = "grey" if is_finished else "red"
    tag_label = "已抢完" if is_finished else "拼手气"
    left_summary = f"剩 {max(0, total_count - claimed_count)}/{total_count} 个"
    summary = (
        f"{clean_sender}的奶币红包（${total_text} · "
        f"{'已抢完' if is_finished else left_summary}）"
    )

    best_hash = ""
    worst_hash = ""
    best_name = ""
    worst_name = ""
    worst_cents = 0
    if is_finished and len(claims) >= 2:
        best_item = max(claims, key=lambda c: c[2])
        worst_item = min(claims, key=lambda c: c[2])
        best_hash, best_name = best_item[0], best_item[1]
        worst_hash, worst_name, worst_cents = worst_item[0], worst_item[1], worst_item[2]

    claim_lines: list[str] = []
    for idx, (c_hash, c_name, c_cents) in enumerate(claims, start=1):
        badges = ""
        if is_finished and len(claims) >= 2:
            if c_hash == best_hash:
                badges = "  <text_tag color='orange'>今日吸奶王</text_tag>"
            elif c_hash == worst_hash:
                badges = "  <text_tag color='grey'>手气最差</text_tag>"
        claim_lines.append(
            f"`{idx:02d}` **{_escape_md(c_name)}** — "
            f"**<font color='red'>${_money2(c_cents / 100.0)}</font>**{badges}"
        )

    claim_md = (
        "\n".join(claim_lines)
        if claim_lines
        else "<font color='grey'>还没人抢，快点下方按钮拼手气！</font>"
    )

    dock_elements: list[dict[str, Any]] = []
    if not is_finished:
        left = max(0, total_count - claimed_count)
        dock_elements.append(
            {
                "tag": "button",
                "type": "danger",
                "width": "fill",
                "text": {
                    "tag": "plain_text",
                    "content": f"🧧 拼手气抢奶币（剩余 {left}/{total_count}）",
                },
                "behaviors": [
                    {
                        "type": "callback",
                        "value": {
                            "action": MILK_RED_PACKET_CLAIM_ACTION,
                            "packet_id": packet_id,
                        },
                    }
                ],
            }
        )
    else:
        if worst_name and len(claims) >= 2:
            roast = pick_red_packet_worst_roast(
                packet_id=packet_id,
                best_name=best_name,
                worst_name=worst_name,
                worst_cents=worst_cents,
            )
        else:
            roast = "红包已全部入账鸡腿加量包，感谢金主散财！"
        dock_elements.append(
            {
                "tag": "markdown",
                "icon": {"tag": "standard_icon", "token": "done_outlined", "color": "orange"},
                "content": _escape_md(roast),
            }
        )

    elements: list[dict[str, Any]] = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px 0px 4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                f"**{_escape_md(clean_sender)}发了一个奶币红包**  "
                                f"<text_tag color='{tag_color}'>{tag_label}</text_tag>"
                            ),
                        }
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "red-50",
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": f"**<font color='red'>${total_text}</font>**",
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>{_escape_md(clean_blessing)} · "
                                f"已抢 {claimed_count}/{total_count} 个</font>"
                            ),
                        },
                    ],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 14px 10px 14px",
                    "elements": [{"tag": "markdown", "content": claim_md}],
                }
            ],
        },
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 16px 14px 16px",
                    "elements": dock_elements,
                }
            ],
        },
    ]

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {
                "text_size": {
                    "title": {"default": "heading-3", "pc": "heading-3", "mobile": "heading-4"},
                    "metric": {"default": "heading-0", "pc": "heading-0", "mobile": "heading-1"},
                    "caption": {"default": "notation", "pc": "notation", "mobile": "notation"},
                }
            },
        },
        "body": {
            "direction": "vertical",
            "padding": "0px",
            "vertical_spacing": "0px",
            "elements": elements,
        },
    }


def format_milk_red_packet_text(
    *,
    sender_name: str,
    total_cents: int,
    total_count: int,
    claimed_count: int,
    blessing: str = "",
) -> str:
    clean_blessing = blessing.strip() or "恭喜发财，鸡腿拿来"
    return (
        f"🧧 {sender_name} 发了一个拼手气奶币红包！\n"
        f"总金额：${_money2(total_cents / 100.0)} 奶币｜"
        f"共 {total_count} 个（已抢 {claimed_count}/{total_count}）\n"
        f"祝福：{clean_blessing}"
    )


def format_milk_plan_usage_text(quota: MilkPlanQuota) -> str:
    booster = (
        f"${_money2(quota.booster_remaining)} / ${_money2(quota.booster_total)} "
        f"({quota.booster_count} 个鸡腿包)"
        if quota.booster_count > 0
        else "暂无鸡腿加量包"
    )
    return (
        f"【{quota.status_label}】{quota.owner_name}的奶力余量\n"
        f"月度基础奶力：剩余 ${_money2(quota.remaining_units)} / ${_money2(quota.total_units)}"
        f"（剩余 {quota.remaining_pct:.1f}%，{quota.reset_days} 天后刷新）\n"
        f"鸡腿加量包：{booster}\n"
        f"{quota.tagline}"
    )


def format_milk_plan_quote_text(quote: MilkPlanQuote) -> str:
    reason_line = f"\n备注事由：{quote.reason}" if quote.reason else ""
    return (
        f"【奶家补贴 {quote.subsidy_pct}%】{quote.beneficiary}向你收奶币\n"
        f"个人实付：¥{_money2(quote.member_cny)}"
        f"（原价 ¥{_money2(quote.original_cny)}，立省 ¥{_money2(quote.subsidy_cny)}）\n"
        f"充值奶力：${_money2(quote.units)} 奶币｜有效期至 {quote.expires_clock}"
        f"{reason_line}\n"
        "（纯娱乐整活账单，不扣真钱）"
    )


def format_milk_plan_paid_text(
    *,
    beneficiary: str,
    payer_name: str,
    units: int,
    member_cny: float,
    reason: str = "",
) -> str:
    reason_line = f"\n备注事由：{reason.strip()}" if reason.strip() else ""
    return (
        f"【奶力已到账】¥{_money2(member_cny)}（${_money2(float(units))} 奶币已入账）\n"
        f"受益人：{beneficiary.strip() or '奶龙'}｜投喂金主：{payer_name.strip() or '神秘奶家人'}"
        f"{reason_line}\n"
        "本龙啃完鸡腿这就安排！"
    )
