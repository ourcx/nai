from __future__ import annotations

import hashlib
from typing import Any

MILK_SHOP_BUY_ACTION = "milk_shop_buy_item"
MILK_BOMB_PASS_ACTION = "milk_bomb_pass"

SHOP_PRICE_HEIST_CENTS = 500  # $5.00
SHOP_PRICE_SCRATCH_CENTS = 1_000  # $10.00
SHOP_PRICE_MEGAPHONE_CENTS = 1_000  # $10.00
SHOP_PRICE_SHIELD_CENTS = 1_200  # $12.00
SHOP_PRICE_BOMB_CENTS = 1_500  # $15.00
SHOP_PRICE_BLIND_BOX_CENTS = 1_500  # $15.00
SHOP_PRICE_CLEAR_CURSE_CENTS = 1_500  # $15.00
SHOP_PRICE_RENAME_CENTS = 2_000  # $20.00
SHOP_PRICE_CURSE_CENTS = 2_500  # $25.00

_HEIST_WIN_LINES = (
    "{robber} 趁 {target} 低头啃鸡腿，闪电顺走 ${amount} 奶币后光速溜走！",
    "漂亮！{robber} 戴着奶龙面罩潜入 {target} 钱包，一把薅走 ${amount} 奶币！",
    "{target} 还在发呆，{robber} 已经提着 ${amount} 奶币和两根鸡腿翻墙跑了！",
)

_HEIST_CAUGHT_LINES = (
    "警报拉响！{robber} 刚伸手就被奶蛙保安一个飞扑按在荷叶上，当场反赔 {target} ${amount}！",
    "翻车现场！{robber} 踩到 {target} 的奶瓶滑倒，被没收 ${amount} 奶币作精神损失费！",
    "奶蛙保安连夜出警：抓获小偷 {robber} 一只，现场罚没 ${amount} 奶币转入 {target} 账户！",
)


def _escape_md(text: object) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _money2(cents: int) -> str:
    return f"{cents / 100.0:.2f}"


def _pick(seed: str, items: tuple[str, ...]) -> str:
    idx = int.from_bytes(hashlib.sha256(seed.encode()).digest()[:4], "big") % len(items)
    return items[idx]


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


def _shelf_item_block(
    *,
    title: str,
    price_label: str,
    price_color: str,
    desc: str,
    hint: str,
    bg_style: str = "grey-50",
) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "margin": "0px 12px 8px 12px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": bg_style,
                "padding": "10px 14px 10px 14px",
                "vertical_spacing": "4px",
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
                                        "content": f"**{title}**",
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
                                            f"<text_tag color='{price_color}'>"
                                            f"{price_label}</text_tag>"
                                        ),
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "tag": "markdown",
                        "text_size": "caption",
                        "content": f"<font color='grey'>{_escape_md(desc)}</font>",
                    },
                    {
                        "tag": "markdown",
                        "text_size": "caption",
                        "content": f"<font color='grey'>用法：{hint}</font>",
                    },
                ],
            }
        ],
    }


def build_milk_shop_card(
    *,
    viewer_name: str,
    balance_cents: int,
    origin_chat_id: str = "",
) -> dict[str, Any]:
    """构建精致的「奶家小卖部」Card 2.0 货架。"""
    bal_text = _money2(balance_cents)
    clean_name = viewer_name.strip() or "奶家人"
    summary = f"奶家小卖部营业中 · {clean_name}可用余额 ${bal_text} 奶币"

    elements: list[dict[str, Any]] = [
        # 标题 + 实时余额胶囊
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
                                            "text_size": "title",
                                            "content": (
                                                "<text_tag color='orange'>营业中</text_tag> "
                                                "**奶家小卖部**"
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
                                                "<font color='grey'>可用余额 </font>"
                                                f"**<font color='orange'>${bal_text}</font>**"
                                            ),
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>欢迎光临 {_escape_md(clean_name)} · "
                                "消费实时从奶力账本扣款</font>"
                            ),
                        },
                    ],
                }
            ],
        },
        # 5 款高节目效果商品（主打爆款暖橙底突出，其余清爽浅灰底保持层次）
        _shelf_item_block(
            title="🎰 奶龙暴击刮刮乐（人气爆款）",
            price_label="$10.00 奶币",
            price_color="orange",
            desc="5% 爆 $100 超级头奖 · 20% 翻倍 $20 · 15% 触发「强制给全群发红包」",
            hint="点下方按钮当场开刮，或发 **@奶龙 刮刮乐**",
            bg_style="orange-50",
        ),
        _shelf_item_block(
            title="💣 鸡腿传球炸弹",
            price_label="$15.00 奶币",
            price_color="red",
            desc="随机 3–7 棒引爆：安全传球白嫖 +$2，炸中倒霉蛋赔 $20 分给全队 + 奶蛙大笑",
            hint="点下方按钮丢进群，或发 **@奶龙 丢炸弹**",
            bg_style="grey-50",
        ),
        _shelf_item_block(
            title="🎭 临时黑称卡（2 小时）",
            price_label="$25.00 奶币",
            price_color="purple",
            desc="强制给对方贴 2 小时搞笑黑称，全群卡片同步改口；本人提前撕掉需 $15 洗白",
            hint="**@奶龙 赐黑称 @群友 荷叶保安队长**（撕掉发 **@奶龙 洗白**）",
            bg_style="grey-50",
        ),
        _shelf_item_block(
            title="🛡️ 奶蛙反伤甲（24 小时）",
            price_label="$12.00 奶币",
            price_color="turquoise",
            desc="暗藏保镖护体，下次被「打劫」或「赐黑称」时 100% 反弹回攻击者脑门",
            hint="点下方按钮装备，或发 **@奶龙 反伤甲**",
            bg_style="grey-50",
        ),
        _shelf_item_block(
            title="🍗 鸡腿打劫卡",
            price_label="$5.00 奶币",
            price_color="blue",
            desc="50% 顺走对方 $5–$20 奶币；50% 被奶蛙保安按住反赔 $10（10 分钟冷却）",
            hint="**@奶龙 打劫 @群友**",
            bg_style="grey-50",
        ),
        # 底部满宽 3 键快捷收银台
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "4px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "12px 16px 14px 16px",
                    "vertical_spacing": "8px",
                    "elements": [
                        {
                            "tag": "column_set",
                            "flex_mode": "none",
                            "horizontal_spacing": "6px",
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
                                                "content": "🎰 刮一张 $10",
                                            },
                                            "behaviors": [
                                                {
                                                    "type": "callback",
                                                    "value": {
                                                        "action": MILK_SHOP_BUY_ACTION,
                                                        "item": "scratch",
                                                        **(
                                                            {"origin_chat_id": origin_chat_id}
                                                            if origin_chat_id
                                                            else {}
                                                        ),
                                                    },
                                                }
                                            ],
                                        }
                                    ],
                                },
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 1,
                                    "elements": [
                                        {
                                            "tag": "button",
                                            "type": "danger",
                                            "width": "fill",
                                            "text": {
                                                "tag": "plain_text",
                                                "content": "💣 丢炸弹 $15",
                                            },
                                            "behaviors": [
                                                {
                                                    "type": "callback",
                                                    "value": {
                                                        "action": MILK_SHOP_BUY_ACTION,
                                                        "item": "bomb",
                                                        **(
                                                            {"origin_chat_id": origin_chat_id}
                                                            if origin_chat_id
                                                            else {}
                                                        ),
                                                    },
                                                }
                                            ],
                                        }
                                    ],
                                },
                                {
                                    "tag": "column",
                                    "width": "weighted",
                                    "weight": 1,
                                    "elements": [
                                        {
                                            "tag": "button",
                                            "type": "default",
                                            "width": "fill",
                                            "text": {
                                                "tag": "plain_text",
                                                "content": "🛡️ 反伤甲 $12",
                                            },
                                            "behaviors": [
                                                {
                                                    "type": "callback",
                                                    "value": {
                                                        "action": MILK_SHOP_BUY_ACTION,
                                                        "item": "shield",
                                                        **(
                                                            {"origin_chat_id": origin_chat_id}
                                                            if origin_chat_id
                                                            else {}
                                                        ),
                                                    },
                                                }
                                            ],
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "tag": "markdown",
                            "icon": {
                                "tag": "standard_icon",
                                "token": "info_outlined",
                                "color": "grey",
                            },
                            "text_size": "caption",
                            "content": (
                                "<font color='grey'>隐藏服务：喊话($10) · 买盲盒券($15) · "
                                "买改名卡($20) 依然可用</font>"
                            ),
                        },
                    ],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def build_milk_heist_card(
    *,
    succeeded: bool,
    robber_name: str,
    target_name: str,
    ticket_cents: int,
    transfer_cents: int,
    robber_remaining_cents: int,
    target_remaining_cents: int,
    heist_id: str,
    reflected_by_shield: bool = False,
) -> dict[str, Any]:
    """构建鸡腿打劫战报 Card 2.0。"""
    amt_text = _money2(transfer_cents)
    ticket_text = _money2(ticket_cents)
    if succeeded:
        tag_color, tag_label = "orange", "打劫得手"
        title = "鸡腿打劫战报"
        hero_bg, hero_color = "orange-50", "orange"
        hero_metric = f"+${amt_text}"
        hero_sub = (
            f"从 {_escape_md(target_name)} 顺走奶币  "
            f"<text_tag color='orange'>门票 ${ticket_text}</text_tag>"
        )
        story = _pick(heist_id, _HEIST_WIN_LINES).format(
            robber=robber_name, target=target_name, amount=amt_text
        )
        summary = f"打劫得手！{robber_name} 顺走了 {target_name} ${amt_text} 奶币"
    elif reflected_by_shield:
        tag_color, tag_label = "purple", "反伤甲触发"
        title = "奶蛙反伤甲弹反战报"
        hero_bg, hero_color = "red-50", "red"
        hero_metric = f"-${amt_text}"
        hero_sub = (
            f"撞上 {_escape_md(target_name)} 的反伤甲 · 加倍反赔  "
            f"<text_tag color='purple'>护盾已消耗</text_tag>"
        )
        story = (
            f"惊天反转！{target_name} 兜里暗藏奶蛙反伤甲，当场把 {robber_name} 弹飞三米，"
            f"加倍赔偿 ${amt_text} 奶币！"
        )
        summary = f"反伤甲触发！{robber_name} 打劫 {target_name} 惨遭弹反，反赔 ${amt_text}"
    else:
        tag_color, tag_label = "red", "保安抓包"
        title = "奶蛙保安执法战报"
        hero_bg, hero_color = "red-50", "red"
        hero_metric = f"-${amt_text}"
        hero_sub = (
            f"反赔给 {_escape_md(target_name)}  "
            f"<text_tag color='red'>门票 ${ticket_text} 已没收</text_tag>"
        )
        story = _pick(heist_id, _HEIST_CAUGHT_LINES).format(
            robber=robber_name, target=target_name, amount=amt_text
        )
        summary = f"打劫翻车！{robber_name} 被奶蛙保安按住，反赔 {target_name} ${amt_text} 奶币"

    fields = [
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": (
                    f"<font color='grey'>行动人 · {_escape_md(robber_name)}</font>\n"
                    f"**剩余 ${_money2(robber_remaining_cents)}**"
                ),
            },
        },
        {
            "is_short": True,
            "text": {
                "tag": "lark_md",
                "content": (
                    f"<font color='grey'>目标 · {_escape_md(target_name)}</font>\n"
                    f"**剩余 ${_money2(target_remaining_cents)}**"
                ),
            },
        },
    ]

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
                                f"**{title}**  "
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
                    "background_style": hero_bg,
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": f"**<font color='{hero_color}'>{hero_metric}</font>**",
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": f"<font color='grey'>{hero_sub}</font>",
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
                                "token": "done_outlined" if succeeded else "warning_outlined",
                                "color": "orange" if succeeded else "red",
                            },
                            "content": _escape_md(story),
                        }
                    ],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def build_milk_megaphone_card(
    *,
    sender_name: str,
    message: str,
    voice_label: str,
    remaining_cents: int,
) -> dict[str, Any]:
    """构建「奶家大喇叭」全群广播 Card 2.0。"""
    clean_sender = sender_name.strip() or "神秘奶家人"
    clean_msg = message.strip()
    summary = f"📢 {clean_sender} 奶家大喇叭：{clean_msg[:30]}"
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
                                f"**{_escape_md(clean_sender)}的奶家大喇叭**  "
                                "<text_tag color='blue'>全群广播</text_tag>"
                            ),
                        }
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
                    "padding": "14px 16px 14px 16px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": f"**「{_escape_md(clean_msg)}」**",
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
                                "color": "blue",
                            },
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>消耗 $10.00 奶币 · {voice_label}已同步播报 · "
                                f"剩余 ${_money2(remaining_cents)}</font>"
                            ),
                        }
                    ],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def build_milk_shop_receipt_card(
    *,
    buyer_name: str,
    item_title: str,
    price_cents: int,
    remaining_cents: int,
    next_tip: str,
) -> dict[str, Any]:
    """构建小卖部购买成功小票 Card 2.0。"""
    clean_buyer = buyer_name.strip() or "奶家人"
    summary = f"购买成功：{clean_buyer} 购入「{item_title}」（-${_money2(price_cents)}）"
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
                                "**小卖部交易成功**  "
                                "<text_tag color='green'>已生效</text_tag>"
                            ),
                        }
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
                    "background_style": "green-50",
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "title",
                            "content": f"**<font color='green'>{_escape_md(item_title)}</font>**",
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>买家：{_escape_md(clean_buyer)} · "
                                f"实付 ${_money2(price_cents)} · "
                                f"剩余 ${_money2(remaining_cents)}</font>"
                            ),
                        },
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
                                "token": "done_outlined",
                                "color": "green",
                            },
                            "content": _escape_md(next_tip),
                        }
                    ],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def build_milk_scratch_card(
    *,
    player_name: str,
    tier: str,
    cost_cents: int,
    reward_cents: int,
    remaining_cents: int,
) -> dict[str, Any]:
    """构建「奶龙暴击刮刮乐」开奖 Card 2.0。"""
    clean = player_name.strip() or "神秘奶家人"
    if tier == "jackpot":
        tag_color, tag_label = "orange", "超级头奖"
        hero_bg, hero_color = "orange-50", "orange"
        metric = f"+${_money2(reward_cents)}"
        sub = "5% 欧皇暴击！全群起立鼓掌"
        note = f"天选奶龙！{clean} 一发入魂刮出 $100.00 超级头奖，快发个红包沾沾喜气！"
    elif tier == "double":
        tag_color, tag_label = "green", "暴击翻倍"
        hero_bg, hero_color = "green-50", "green"
        metric = f"+${_money2(reward_cents)}"
        sub = "双倍回本 · 稳赚 $10.00"
        note = f"手气不错！{clean} 刮出双倍鸡腿奖，净赚 $10.00 奶币已入账！"
    elif tier == "force_red_packet":
        tag_color, tag_label = "red", "强制散财"
        hero_bg, hero_color = "red-50", "red"
        metric = "请全群吃鸡腿！"
        sub = "触发隐藏事件 · 已自动替你发出拼手气红包"
        note = f"笑死！{clean} 刮出「强制散财签」，本龙已贴心从你钱包掏钱给全群发红包！"
    elif tier == "small":
        tag_color, tag_label = "neutral", "安慰鸡腿"
        hero_bg, hero_color = "grey-50", "grey"
        metric = f"+${_money2(reward_cents)}"
        sub = f"投入 ${_money2(cost_cents)} · 血亏 $7.00"
        note = f"{clean} 刮出一根迷你鸡腿骨头（+$3.00），建议再来一张回回血（笑）"
    else:
        tag_color, tag_label = "grey", "谢谢惠顾"
        hero_bg, hero_color = "grey-50", "grey"
        metric = "$0.00"
        sub = f"投入 ${_money2(cost_cents)} · 颗粒无收"
        note = f"本龙替 {clean} 擦干眼泪：刮了个寂寞，下次一定出头奖！"

    summary = f"🎰 {clean} 刮刮乐开奖：{tag_label}（{metric}）"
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
                                f"**{_escape_md(clean)}的暴击刮刮乐**  "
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
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": hero_bg,
                    "padding": "14px 16px 14px 16px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": f"**<font color='{hero_color}'>{metric}</font>**",
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>{sub} · "
                                f"剩余 ${_money2(remaining_cents)}</font>"
                            ),
                        },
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
                            "content": _escape_md(note),
                        },
                        {
                            "tag": "button",
                            "type": "primary",
                            "width": "fill",
                            "text": {"tag": "plain_text", "content": "🎰 再刮一张（$10）"},
                            "behaviors": [
                                {
                                    "type": "callback",
                                    "value": {
                                        "action": MILK_SHOP_BUY_ACTION,
                                        "item": "scratch",
                                        "update_in_place": True,
                                    },
                                }
                            ],
                        },
                    ],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def build_milk_bomb_card(
    *,
    bomb_id: str,
    starter_name: str,
    pass_count: int,
    exploded: bool = False,
    loser_name: str = "",
    penalty_cents: int = 0,
    history: tuple[tuple[str, str, int], ...] = (),
) -> dict[str, Any]:
    """构建「鸡腿传球炸弹」实时互动 Card 2.0。"""
    clean_starter = starter_name.strip() or "神秘奶家人"
    tag_color = "red" if exploded else "orange"
    tag_label = "已引爆" if exploded else f"已传 {pass_count} 棒"
    summary = (
        f"💥 鸡腿炸弹引爆！{loser_name} 被炸飞 ${_money2(penalty_cents)}"
        if exploded
        else f"💣 {clean_starter} 丢出了一颗鸡腿传球炸弹（已传 {pass_count} 棒）"
    )

    lines: list[str] = []
    for idx, (_, name, delta) in enumerate(history, start=1):
        if delta >= 0:
            lines.append(
                f"`第{idx}棒` **{_escape_md(name)}** — "
                f"<font color='green'>安全过关 +${_money2(delta)}</font>"
            )
        else:
            lines.append(
                f"`第{idx}棒` **{_escape_md(name)}** — "
                f"**<font color='red'>💥 当场引爆 -${_money2(-delta)}</font>**"
            )
    chain_md = (
        "\n".join(lines)
        if lines
        else "<font color='grey'>导火索滋滋作响！快点下方按钮接棒白嫖 +$2 奶币</font>"
    )

    dock_elements: list[dict[str, Any]] = []
    if not exploded:
        dock_elements.append(
            {
                "tag": "button",
                "type": "danger",
                "width": "fill",
                "text": {"tag": "plain_text", "content": "🏃 接棒传给下家（安全白嫖 +$2）"},
                "behaviors": [
                    {
                        "type": "callback",
                        "value": {
                            "action": MILK_BOMB_PASS_ACTION,
                            "bomb_id": bomb_id,
                        },
                    }
                ],
            }
        )
    else:
        dock_elements.append(
            {
                "tag": "markdown",
                "icon": {"tag": "standard_icon", "token": "warning_outlined", "color": "red"},
                "content": _escape_md(
                    f"BOOM！{loser_name} 手慢了一步被炸成爆炸头，${_money2(penalty_cents)} "
                    "奶币已平分给前面安全传球的奶家人！"
                ),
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
                                f"**{_escape_md(clean_starter)}的鸡腿传球炸弹**  "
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
                    "background_style": "red-50" if exploded else "orange-50",
                    "padding": "12px 14px 12px 14px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": (
                                f"**<font color='red'>💥 -${_money2(penalty_cents)}</font>**"
                                if exploded
                                else "**<font color='orange'>💣 滋滋作响…</font>**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>倒霉蛋：{_escape_md(loser_name)} · "
                                "罚金已瓜分完毕</font>"
                                if exploded
                                else "<font color='grey'>随机 3–7 棒引爆 · 每安全传 1 棒白嫖 $2 · "
                                "炸中倒霉蛋赔 $20</font>"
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
                    "elements": [{"tag": "markdown", "content": chain_md}],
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
    return _card_shell(summary, elements)


def build_milk_curse_card(
    *,
    reflected: bool,
    caster_name: str,
    victim_name: str,
    nickname: str,
    expires_clock: str,
    cost_cents: int,
    caster_remaining_cents: int,
) -> dict[str, Any]:
    """构建「临时黑称卡」生效/反弹 Card 2.0。"""
    if reflected:
        tag_color, tag_label = "orange", "反伤甲弹反"
        hero_bg, hero_color = "orange-50", "orange"
        title = "黑称卡惨遭反弹！"
        note = (
            f"哈哈哈哈！对方装备了奶蛙反伤甲，黑称「{nickname}」当场贴回了施法者 "
            f"{victim_name} 自己脑门上（有效期至 {expires_clock}）！"
        )
        summary = f"🛡️ 反伤甲弹反！{victim_name} 自己喜提黑称「{nickname}」"
    else:
        tag_color, tag_label = "purple", "2 小时生效"
        hero_bg, hero_color = "purple-50", "purple"
        title = "临时黑称贴脸成功"
        note = (
            f"{caster_name} 豪掷 ${_money2(cost_cents)} 给 {victim_name} 贴上黑称"
            f"（有效期至 {expires_clock}），想提前撕掉请发「@奶龙 洗白」（$15）！"
        )
        summary = f"🎭 {victim_name} 被贴上临时黑称「{nickname}」"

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
                                f"**{title}**  "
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
            "margin": "0px 12px 12px 12px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": hero_bg,
                    "padding": "14px 16px 14px 16px",
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "metric",
                            "content": (
                                f"**<font color='{hero_color}'>"
                                f"「{_escape_md(nickname)}」</font>**"
                            ),
                        },
                        {
                            "tag": "markdown",
                            "text_align": "center",
                            "text_size": "caption",
                            "content": (
                                f"<font color='grey'>当前头顶黑称：{_escape_md(victim_name)} · "
                                f"有效期至 {expires_clock} · "
                                f"施法者剩余 ${_money2(caster_remaining_cents)}</font>"
                            ),
                        },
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
                    "elements": [{"tag": "markdown", "content": _escape_md(note)}],
                }
            ],
        },
    ]
    return _card_shell(summary, elements)


def format_milk_shop_text(*, viewer_name: str, balance_cents: int) -> str:
    return (
        f"【奶家小卖部】{viewer_name} 可用余额：${_money2(balance_cents)} 奶币\n"
        "1. 🎰 奶龙暴击刮刮乐（$10）：发「刮刮乐」，5% 爆 $100 / 20% 翻倍 / 15% 强制散财\n"
        "2. 💣 鸡腿传球炸弹（$15）：发「丢炸弹」，安全传球 +$2，炸中倒霉蛋赔 $20\n"
        "3. 🎭 临时黑称卡（$25）：发「赐黑称 @群友 黑称」，贴 2 小时黑称（洗白 $15）\n"
        "4. 🛡️ 奶蛙反伤甲（$12）：发「反伤甲」，24h 内 100% 反弹打劫或黑称\n"
        "5. 🍗 鸡腿打劫卡（$5）：发「打劫 @群友」，50% 顺走 $5-$20"
    )


FIGURINES_3D: tuple[dict[str, str], ...] = (
    {
        "slug": "nai_drumstick",
        "emoji": "🍗",
        "name": "奶鸡腿",
        "series": "限定款 · 01",
        "tagline": "左手大鸡腿，右手奶力值，群里头号干饭王",
        "keywords": "鸡腿 奶鸡腿 干饭 奶龙 drumstick 1 01",
    },
    {
        "slug": "nai_coder",
        "emoji": "💻",
        "name": "奶程序员",
        "series": "打工人 · 02",
        "tagline": "需求改了八百遍，头发没了但奶力还在燃烧",
        "keywords": "程序 程序员 码农 代码 打工人 coder 2 02",
    },
    {
        "slug": "sigma_naiwa",
        "emoji": "🕶️",
        "name": "西格玛奶蛙",
        "series": "隐藏款 · 03",
        "tagline": "情绪稳定，眼神拉丝，拒绝一切精神内耗",
        "keywords": "西格玛 奶蛙 蛙 sigma naiwa 3 03",
    },
    {
        "slug": "nailong_classic",
        "emoji": "🦖",
        "name": "经典奶龙",
        "series": "4K PBR · 04",
        "tagline": "圆滚滚小黄龙本体，双爪一举，奶力拉满",
        "keywords": "奶龙 经典奶龙 小黄龙 经典 nailong classic 4 04",
    },
)


def resolve_3d_figurine(query: str = "") -> dict[str, str]:
    cleaned = query.strip().lower()
    if cleaned:
        for item in FIGURINES_3D:
            if cleaned in item["slug"] or cleaned in item["name"].lower():
                return item
            if any(tok in cleaned for tok in item["keywords"].split()):
                return item
    return FIGURINES_3D[0]


def build_3d_showcase_card(
    *,
    base_url: str,
    selected_slug: str = "nai_drumstick",
) -> dict[str, Any]:
    clean_base = base_url.rstrip("/")
    selected = next(
        (item for item in FIGURINES_3D if item["slug"] == selected_slug),
        FIGURINES_3D[0],
    )
    main_url = f"{clean_base}/3d/?model={selected['slug']}"
    elements: list[dict[str, Any]] = [
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "14px 16px 10px 16px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "vertical_spacing": "4px",
                    "elements": [
                        {
                            "tag": "markdown",
                            "text_size": "title",
                            "content": "**奶家 3D 手办展柜**",
                        },
                        {
                            "tag": "markdown",
                            "text_size": "caption",
                            "content": (
                                "<font color='grey'>Tripo 3D 实模 · "
                                "支持 360° 旋转、戳一戳、切换灯光、手机 AR 与 .glb 下载</font>"
                            ),
                        },
                    ],
                }
            ],
        },
    ]
    for item in FIGURINES_3D:
        is_sel = item["slug"] == selected["slug"]
        item_url = f"{clean_base}/3d/?model={item['slug']}"
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "margin": "0px 12px 8px 12px",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "background_style": "yellow-50" if is_sel else "grey-50",
                        "padding": "10px 14px 10px 14px",
                        "vertical_spacing": "4px",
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
                                                "content": (
                                                    f"**{item['emoji']} {item['name']}** "
                                                    f"<font color='grey'>· {item['series']}</font>"
                                                ),
                                            },
                                            {
                                                "tag": "markdown",
                                                "text_size": "caption",
                                                "content": (
                                                    f"<font color='grey'>{item['tagline']}</font>"
                                                ),
                                            },
                                        ],
                                    },
                                    {
                                        "tag": "column",
                                        "width": "auto",
                                        "vertical_align": "center",
                                        "elements": [
                                            {
                                                "tag": "button",
                                                "text": {"tag": "plain_text", "content": "去盘它"},
                                                "type": "primary" if is_sel else "default",
                                                "size": "small",
                                                "behaviors": [
                                                    {"type": "open_url", "default_url": item_url}
                                                ],
                                            }
                                        ],
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
        )
    elements.append(
        {
            "tag": "column_set",
            "flex_mode": "none",
            "margin": "4px 0px 0px 0px",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "background_style": "grey-50",
                    "padding": "10px 16px 12px 16px",
                    "elements": [
                        {
                            "tag": "button",
                            "text": {
                                "tag": "plain_text",
                                "content": (
                                    f"打开 3D 展柜（{selected['emoji']} {selected['name']}）"
                                ),
                            },
                            "type": "primary",
                            "width": "fill",
                            "behaviors": [{"type": "open_url", "default_url": main_url}],
                        }
                    ],
                }
            ],
        }
    )
    return _card_shell(f"奶家 3D 手办展柜 · {selected['name']}", elements)


def format_3d_showcase_text(*, base_url: str, selected_slug: str = "nai_drumstick") -> str:
    clean_base = base_url.rstrip("/")
    selected = next(
        (item for item in FIGURINES_3D if item["slug"] == selected_slug),
        FIGURINES_3D[0],
    )
    lines = [
        f"【奶家 3D 手办展柜】当前推荐：{selected['emoji']} {selected['name']}",
        f"360° 旋转 / 戳一戳 / 手机 AR：{clean_base}/3d/?model={selected['slug']}",
        "全部 3 款实模：",
    ]
    for item in FIGURINES_3D:
        lines.append(f"- {item['emoji']} {item['name']}：{clean_base}/3d/?model={item['slug']}")
    return "\n".join(lines)
