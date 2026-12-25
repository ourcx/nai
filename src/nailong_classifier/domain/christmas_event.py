"""奶家圣诞特别篇：赛博平安果、挂圣诞袜与圣诞限定彩蛋规则及卡片渲染。"""

from __future__ import annotations

import hashlib
import os
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

CHRISTMAS_APPLE_BITE_ACTION = "christmas_apple_bite"
CHRISTMAS_STOCKING_OPEN_ACTION = "christmas_stocking_open"

CHRISTMAS_EVENT_START_MONTH_DAY = (12, 24)
CHRISTMAS_EVENT_END_MONTH_DAY = (12, 27)
CHRISTMAS_EVENT_FORCE_ENV = "NAILONG_CHRISTMAS_EVENT_FORCE"

DAILY_APPLE_SEND_LIMIT = 3
MAX_BLESSING_LENGTH = 80
MAX_WISH_LENGTH = 100
CHRISTMAS_EGG_CHARACTER = "奶平安果"

_TRUTHY_VALUES = {"1", "true", "yes", "on"}
_FALSY_VALUES = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class AppleTier:
    code: str
    name: str
    emoji: str
    tag_color: str
    weight: int
    min_cents: int
    max_cents: int
    unlock_egg: bool
    bite_quotes: tuple[str, ...]


APPLE_TIERS: tuple[AppleTier, ...] = (
    AppleTier(
        code="fuji",
        name="脆甜红富士",
        emoji="🍎",
        tag_color="red",
        weight=55,
        min_cents=200,
        max_cents=500,
        unlock_egg=False,
        bite_quotes=(
            "咔嚓一声脆到掉渣！明年需求少改一版，鸡腿多加两根～",
            "一口咬出满格平安奶运，愿你上线零回滚、下班不堵车！",
            "红彤彤的赛博祝福已签收，今晚烦恼自动清零～",
            "脆甜多汁！本龙宣布你今天的含奶量与平安指数双双满格！",
        ),
    ),
    AppleTier(
        code="sugar_heart",
        name="高原冰糖心",
        emoji="🍯",
        tag_color="orange",
        weight=25,
        min_cents=500,
        max_cents=900,
        unlock_egg=False,
        bite_quotes=(
            "切开全是晶莹糖心！甜度爆表，愿你新的一年事事顺心又高薪～",
            "稀有冰糖心加持！连奶蛙看了都把荷叶让出来给你当坐垫！",
            "这颗果子甜进代码里了，祝你明年写的每一行都能一次过审！",
        ),
    ),
    AppleTier(
        code="nailong_bite",
        name="奶龙偷咬一口款",
        emoji="🦖",
        tag_color="yellow",
        weight=13,
        min_cents=300,
        max_cents=800,
        unlock_egg=False,
        bite_quotes=(
            "咦？包装袋上有个牙印！本龙发誓只帮你试了试甜不甜，赔你一笔奶币封口费～",
            "奶龙护送途中没忍住啃了一小角，连夜往里面塞了点奶币当补偿！",
            "虽被本龙提前质检过一口，但平安祝福一点没少，还附赠奶龙口水开光！",
        ),
    ),
    AppleTier(
        code="golden_ssr",
        name="传说赛博金苹果 SSR",
        emoji="✨",
        tag_color="purple",
        weight=7,
        min_cents=1200,
        max_cents=2000,
        unlock_egg=True,
        bite_quotes=(
            "金光炸屏！！全群稀有的赛博金苹果被你咬中了，圣诞限定奶平安果闻香而来！",
            "欧皇降临！金苹果核里藏着双倍圣诞奶运与一只活蹦乱跳的奶平安果！",
        ),
    ),
)

_APPLE_TIER_BY_CODE: dict[str, AppleTier] = {tier.code: tier for tier in APPLE_TIERS}

DEFAULT_APPLE_BLESSINGS: tuple[str, ...] = (
    "平安夜快乐！愿你岁岁常欢愉，年年吃鸡腿～",
    "送你一颗赛博平安果，祝你代码零报错、生活全高光！",
    "圣诞铃声响叮当，烦恼统统打包送去漂流瓶！",
    "咬一口脆甜平安果，今年没实现的小愿望明年统统兑现！",
)

SANTA_NAILONG_REPLIES: tuple[str, ...] = (
    (
        "🎅 圣诞奶龙爬烟囱差点卡住，但还是把你的愿望记在小本本上啦！"
        "先奉上圣诞奶币红包，剩下的靠我们一起冲～"
    ),
    (
        "🎅 Ho Ho Ho！本龙连夜盘点完仓库：你要的超级好运正在加急配送，"
        "先塞进袜子一笔圣诞奶币和一根赛博鸡腿！"
    ),
    "🎅 奶蛙拉雪橇拉到腿软，总算把礼物送到你袜子里了！愿你这个冬天温暖自在、天天有惊喜～",
    "🎅 收到你的圣诞许愿啦！本龙已用最高优先级盖章批复，附赠圣诞暖心奶币，祝你平安喜乐、万事胜意！",
    "🎅 叮咚！圣诞奶龙翻遍了 109 位奶家族的压箱底库存，为你挑出这份闪闪发光的圣诞回礼～",
)

STOCKING_EGG_UNLOCK_PERCENT = 25


def is_christmas_event_active(now: datetime | date | None = None) -> bool:
    """判断当前是否处于圣诞特别篇活动窗口（12/24–12/27），支持环境变量覆盖。"""
    override = os.environ.get(CHRISTMAS_EVENT_FORCE_ENV, "").strip().lower()
    if override in _TRUTHY_VALUES:
        return True
    if override in _FALSY_VALUES:
        return False
    today = now.date() if isinstance(now, datetime) else (now or date.today())
    md = (today.month, today.day)
    return CHRISTMAS_EVENT_START_MONTH_DAY <= md <= CHRISTMAS_EVENT_END_MONTH_DAY


def christmas_season_year(now: datetime | date | None = None) -> int:
    today = now.date() if isinstance(now, datetime) else (now or date.today())
    return today.year


def apple_tier_for_code(code: str) -> AppleTier:
    return _APPLE_TIER_BY_CODE.get(code, APPLE_TIERS[0])


def roll_apple_tier(rng: secrets.SystemRandom | None = None) -> AppleTier:
    generator = rng or secrets.SystemRandom()
    total = sum(item.weight for item in APPLE_TIERS)
    roll = generator.randrange(total)
    acc = 0
    for item in APPLE_TIERS:
        acc += item.weight
        if roll < acc:
            return item
    return APPLE_TIERS[0]


def roll_apple_reward(
    tier: AppleTier,
    *,
    rng: secrets.SystemRandom | None = None,
) -> tuple[int, str]:
    generator = rng or secrets.SystemRandom()
    # 金额按 $0.50 步进更整齐美观
    step = 50
    steps = max(1, (tier.max_cents - tier.min_cents) // step)
    cents = tier.min_cents + generator.randint(0, steps) * step
    quote = generator.choice(tier.bite_quotes)
    return cents, quote


def roll_stocking_reward(
    *,
    rng: secrets.SystemRandom | None = None,
) -> tuple[int, str, bool]:
    generator = rng or secrets.SystemRandom()
    cents = 600 + generator.randint(0, 24) * 50  # $6.00 ~ $18.00
    reply = generator.choice(SANTA_NAILONG_REPLIES)
    unlock_egg = generator.randrange(100) < STOCKING_EGG_UNLOCK_PERCENT
    return cents, reply, unlock_egg


def pick_default_blessing(seed: str) -> str:
    idx = int.from_bytes(hashlib.sha256(seed.encode()).digest()[:4], "big") % len(
        DEFAULT_APPLE_BLESSINGS
    )
    return DEFAULT_APPLE_BLESSINGS[idx]


def _escape_md(text: object) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _money2(cents: int) -> str:
    return f"{cents / 100.0:.2f}"


def _card_shell(summary: str, elements: list[dict[str, Any]]) -> dict[str, Any]:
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


def build_cyber_apple_card(
    *,
    apple_id: str,
    sender_name: str,
    recipient_name: str,
    blessing: str,
    tier_code: str,
    opened: bool,
    reward_cents: int = 0,
    bite_quote: str = "",
    egg_unlocked: bool = False,
) -> dict[str, Any]:
    """构建赛博平安果 Card 2.0 互动卡片（未咬开 / 已咬开状态）。"""
    tier = apple_tier_for_code(tier_code)
    s_name = _escape_md(sender_name.strip() or "奶家人")
    r_name = _escape_md(recipient_name.strip() or "奶家人")
    safe_blessing = _escape_md(blessing.strip() or DEFAULT_APPLE_BLESSINGS[0])

    if not opened:
        summary = f"🍎 {sender_name} 送给 {recipient_name} 一颗赛博平安果"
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
                        "padding": "0px 4px",
                        "vertical_spacing": "4px",
                        "elements": [
                            {
                                "tag": "markdown",
                                "text_size": "title",
                                "content": (
                                    "<text_tag color='red'>圣诞特别篇</text_tag> "
                                    "**收到一颗赛博平安果！**"
                                ),
                            },
                            {
                                "tag": "markdown",
                                "text_size": "caption",
                                "content": (
                                    f"<font color='grey'>来自 **{s_name}** · 赠予 **{r_name}**"
                                    f" · 编号 #{_escape_md(apple_id)}</font>"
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
                        "background_style": "red-50",
                        "padding": "12px 14px",
                        "vertical_spacing": "6px",
                        "elements": [
                            {
                                "tag": "markdown",
                                "content": f"🎁 **神秘平安果包装盒**\n「{safe_blessing}」",
                            },
                            {
                                "tag": "markdown",
                                "text_size": "caption",
                                "content": (
                                    "<font color='grey'>请收礼人点击下方按钮咬一口，"
                                    "揭晓果子品种并领取随机圣诞奶币～</font>"
                                ),
                            },
                        ],
                    }
                ],
            },
            {
                "tag": "column_set",
                "flex_mode": "none",
                "margin": "0px 12px 14px 12px",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "elements": [
                            {
                                "tag": "button",
                                "type": "primary",
                                "width": "fill",
                                "text": {
                                    "tag": "plain_text",
                                    "content": f"🍎 {recipient_name} 咬一口",
                                    "text_align": "center",
                                },
                                "behaviors": [
                                    {
                                        "type": "callback",
                                        "value": {
                                            "action": CHRISTMAS_APPLE_BITE_ACTION,
                                            "apple_id": apple_id,
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        ]
        return _card_shell(summary, elements)

    summary = (
        f"{tier.emoji} {recipient_name} 咬开了 {sender_name} 的{tier.name}"
        f"（+${_money2(reward_cents)}）"
    )
    elements = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                f"<text_tag color='{tier.tag_color}'>{tier.name}</text_tag> "
                                f"**{tier.emoji} 赛博平安果已咬开**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>**{s_name}** → **{r_name}**"
                                f" · 掉落 **${_money2(reward_cents)} 奶币**</font>"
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
                    "background_style": "yellow-50" if tier.code == "golden_ssr" else "grey-50",
                    "padding": "12px 14px",
                    "vertical_spacing": "6px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "content": f"💌 **祝福纸条**：{safe_blessing}",
                        },
                        {
                            "tag": "markdown",
                            "content": f"✨ **平安签语**：{_escape_md(bite_quote)}",
                        },
                    ],
                }
            ],
        },
    ]
    if egg_unlocked:
        elements.append(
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
                        "padding": "10px 14px",
                        "elements": [
                            {
                                "tag": "markdown",
                                "content": (
                                    f"🎄 **彩蛋触发！** 已为 **{r_name}** 点亮圣诞限定角色"
                                    f" **【{CHRISTMAS_EGG_CHARACTER}】**（彩蛋限定 ★★★★）！"
                                    "发「奶家族图鉴」即可查看～"
                                ),
                            }
                        ],
                    }
                ],
            }
        )
    elements.append(
        {
            "tag": "markdown",
            "margin": "0px 16px 12px 16px",
            "text_size": "caption",
            "content": (
                "<font color='grey'>发「送平安果 @群友 祝福语」回赠一颗"
                " · 发「平安果榜」看全群人气榜</font>"
            ),
        }
    )
    return _card_shell(summary, elements)


def build_christmas_hub_card(
    *,
    year: int,
    active: bool,
    stockings: Sequence[tuple[str, str, bool]],
    total_apples: int,
    viewer_has_stocking: bool,
    viewer_stocking_opened: bool,
    viewer_name: str,
) -> dict[str, Any]:
    """构建群聊「奶家圣诞树 / 圣诞特别篇」总览卡片。"""
    status_tag = (
        "<text_tag color='red'>12/24–12/27 进行中</text_tag>"
        if active
        else "<text_tag color='grey'>活动已收官</text_tag>"
    )
    summary = (
        f"🎄 {year} 奶家圣诞特别篇 · 全群已挂 {len(stockings)} 只圣诞袜"
        f" / 互送 {total_apples} 颗平安果"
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
                    "padding": "0px 4px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": f"{status_tag} **🎄 {year} 奶家圣诞特别篇**",
                        },
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>本群已挂 **{len(stockings)}** 只圣诞袜"
                                f" · 已派送 **{total_apples}** 颗赛博平安果</font>"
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
                    "background_style": "red-50",
                    "padding": "10px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "content": (
                                "**🍎 赛博平安果**\n"
                                "发 `送平安果 @群友 祝福语`（每天免费 3 颗），收礼人点「咬一口」"
                                "拆随机奶币与平安签语，咬出 **传说金苹果 SSR** 直出圣诞彩蛋角色！"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "content": (
                                "**🧦 挂圣诞袜许愿**\n"
                                "发 `挂圣诞袜 你的愿望` 把袜子挂上群圣诞树，"
                                "再点下方按钮或发 `拆圣诞袜` 领圣诞奶龙回礼与奶币！"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "content": (
                                f"**🎁 圣诞限定彩蛋**\n"
                                f"全新 ★★★★ 彩蛋角色 **【{CHRISTMAS_EGG_CHARACTER}】** 已上线图鉴！"
                                "可发口令 `奶平安果` / `圣诞彩蛋` 或咬出金苹果、拆圣诞袜解锁。"
                            ),
                        },
                    ],
                }
            ],
        },
    ]

    if stockings:
        lines = []
        for idx, (owner_name, wish, opened) in enumerate(stockings[:8], start=1):
            badge = "🎁 已拆" if opened else "🧦 挂树中"
            short_wish = wish if len(wish) <= 26 else f"{wish[:25]}…"
            lines.append(
                f"{idx}. **{_escape_md(owner_name)}**（{badge}）：{_escape_md(short_wish)}"
            )
        if len(stockings) > 8:
            lines.append(f"… 还有另外 {len(stockings) - 8} 只圣诞袜正在树梢晃悠")
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "margin": "0px 12px 10px 12px",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "background_style": "grey-50",
                        "padding": "10px 14px",
                        "vertical_spacing": "4px",
                        "elements": [
                            {"tag": "markdown", "content": "**🎄 本群圣诞许愿墙**"},
                            {
                                "tag": "markdown",
                                "text_size": "caption",
                                "content": "\n".join(lines),
                            },
                        ],
                    }
                ],
            }
        )

    if active and viewer_has_stocking and not viewer_stocking_opened:
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "margin": "0px 12px 14px 12px",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "elements": [
                            {
                                "tag": "button",
                                "type": "primary",
                                "width": "fill",
                                "text": {
                                    "tag": "plain_text",
                                    "content": f"🎁 拆开 {viewer_name} 的圣诞袜",
                                    "text_align": "center",
                                },
                                "behaviors": [
                                    {
                                        "type": "callback",
                                        "value": {
                                            "action": CHRISTMAS_STOCKING_OPEN_ACTION,
                                            "season_year": year,
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        )
    else:
        elements.append(
            {
                "tag": "markdown",
                "margin": "0px 16px 12px 16px",
                "text_size": "caption",
                "content": (
                    "<font color='grey'>快捷指令：送平安果 @群友 · 挂圣诞袜 愿望 · "
                    "拆圣诞袜 · 我的平安果 · 平安果榜</font>"
                ),
            }
        )
    return _card_shell(summary, elements)


def build_stocking_card(
    *,
    year: int,
    owner_name: str,
    wish: str,
    opened: bool,
    reward_cents: int = 0,
    santa_reply: str = "",
    egg_unlocked: bool = False,
    total_group_stockings: int = 1,
    updated: bool = False,
) -> dict[str, Any]:
    """构建挂圣诞袜 / 拆圣诞袜结果 Card 2.0 卡片。"""
    o_name = _escape_md(owner_name.strip() or "奶家人")
    safe_wish = _escape_md(wish.strip() or "新年暴富不加班，鸡腿天天管够！")
    if not opened:
        action_title = "圣诞袜愿望已更新" if updated else "圣诞袜挂上树啦！"
        summary = f"🧦 {owner_name} 把圣诞袜挂上了本群圣诞树"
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
                        "padding": "0px 4px",
                        "vertical_spacing": "4px",
                        "elements": [
                            {
                                "tag": "markdown",
                                "text_size": "title",
                                "content": (
                                    f"<text_tag color='red'>第 {total_group_stockings} 只挂件"
                                    f"</text_tag> **🧦 {action_title}**"
                                ),
                            },
                            {
                                "tag": "markdown",
                                "text_size": "caption",
                                "content": (
                                    f"<font color='grey'>许愿人：**{o_name}**"
                                    f" · {year} 圣诞特别篇</font>"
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
                        "background_style": "red-50",
                        "padding": "12px 14px",
                        "vertical_spacing": "4px",
                        "elements": [
                            {"tag": "markdown", "content": f"✨ **心愿纸条**：{safe_wish}"},
                            {
                                "tag": "markdown",
                                "text_size": "caption",
                                "content": (
                                    "<font color='grey'>圣诞奶龙已连夜塞好回礼，"
                                    "点击下方按钮或发「拆圣诞袜」随时开箱！</font>"
                                ),
                            },
                        ],
                    }
                ],
            },
            {
                "tag": "column_set",
                "flex_mode": "none",
                "margin": "0px 12px 14px 12px",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "elements": [
                            {
                                "tag": "button",
                                "type": "primary",
                                "width": "fill",
                                "text": {
                                    "tag": "plain_text",
                                    "content": "🎁 拆开我的圣诞袜",
                                    "text_align": "center",
                                },
                                "behaviors": [
                                    {
                                        "type": "callback",
                                        "value": {
                                            "action": CHRISTMAS_STOCKING_OPEN_ACTION,
                                            "season_year": year,
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        ]
        return _card_shell(summary, elements)

    summary = f"🎁 {owner_name} 拆开了圣诞袜，获得 ${_money2(reward_cents)} 奶币！"
    elements = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "0px 12px 10px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "padding": "0px 4px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                f"<text_tag color='orange'>+${_money2(reward_cents)} 奶币"
                                f"</text_tag> **🎁 {o_name} 拆开了圣诞袜！**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": f"<font color='grey'>原愿望：{safe_wish}</font>",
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
                    "background_style": "yellow-50",
                    "padding": "12px 14px",
                    "elements": [
                        {"tag": "markdown", "content": _escape_md(santa_reply)},
                    ],
                }
            ],
        },
    ]
    if egg_unlocked:
        elements.append(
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
                        "padding": "10px 14px",
                        "elements": [
                            {
                                "tag": "markdown",
                                "content": (
                                    f"🎄 **袜底惊喜彩蛋！** 里面竟然还躲着一只"
                                    f" **【{CHRISTMAS_EGG_CHARACTER}】**（彩蛋限定 ★★★★），"
                                    "已自动点亮你的奶家族图鉴！"
                                ),
                            }
                        ],
                    }
                ],
            }
        )
    elements.append(
        {
            "tag": "markdown",
            "margin": "0px 16px 12px 16px",
            "text_size": "caption",
            "content": (
                "<font color='grey'>发「圣诞树」查看全群许愿墙"
                " · 发「送平安果 @群友」继续传递好运</font>"
            ),
        }
    )
    return _card_shell(summary, elements)


def build_apple_leaderboard_card(
    *,
    year: int,
    top_receivers: Sequence[tuple[str, int, int]],
    top_senders: Sequence[tuple[str, int]],
    total_apples: int,
) -> dict[str, Any]:
    """构建本群「平安果榜」Card 2.0 卡片。"""
    summary = f"🍎 {year} 本群平安果榜 · 共互送 {total_apples} 颗"
    medals = ("🥇", "🥈", "🥉")
    recv_lines = [
        (
            f"{medals[i] if i < 3 else f'{i + 1}.'} **{_escape_md(name)}**"
            f" · 收到 **{cnt}** 颗（含金苹果 {ssr} 颗）"
        )
        for i, (name, cnt, ssr) in enumerate(top_receivers[:8])
    ] or ["暂无收果记录，快发「送平安果 @群友」开启圣诞第一颗！"]
    send_lines = [
        f"{medals[i] if i < 3 else f'{i + 1}.'} **{_escape_md(name)}** · 送出 **{cnt}** 颗"
        for i, (name, cnt) in enumerate(top_senders[:5])
    ] or ["暂无派果记录～"]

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
                    "padding": "0px 4px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": (
                                "<text_tag color='red'>圣诞人气榜</text_tag> "
                                f"**🍎 {year} 赛博平安果榜**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>本群累计互送 **{total_apples}** 颗"
                                "赛博平安果</font>"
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
                    "background_style": "red-50",
                    "padding": "10px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {"tag": "markdown", "content": "**🏆 最受欢迎收果王**"},
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": "\n".join(recv_lines),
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
                    "padding": "10px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {"tag": "markdown", "content": "**🎅 圣诞散财派果王**"},
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": "\n".join(send_lines),
                        },
                    ],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def format_christmas_closed_notice() -> str:
    return (
        "🎄 奶家圣诞特别篇仅在 12/24–12/27 限时开放，今年圣诞记得回来互送赛博平安果和挂圣诞袜哦～\n"
        "（随时可发「我的平安果」「平安果榜」「圣诞树」查看历史记录）"
    )
