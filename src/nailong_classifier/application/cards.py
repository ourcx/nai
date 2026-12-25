from __future__ import annotations

import secrets
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..classification.model import Prediction
from ..domain.milk_family import FAMILY_CHARACTERS
from ..domain.milk_fortune import MilkFortune
from ..domain.milk_kinship import (
    pick_free_kinship_accept,
    pick_free_kinship_dissolve,
    pick_free_kinship_proposal,
    pick_free_kinship_reject,
    pick_milk_egg_hatch_line,
    pick_milk_egg_waiting_line,
)
from ..domain.rarity import Rarity
from ..persistence.storage import AssetRecord, CatalogStats, DailyStats, ObservationRecord
from .command_parsers import (
    DISPLAY_LABELS,
    format_catalog_caption,
    is_milky_other,
    milk_concentration,
    other_reaction,
)

CARD_ASSET_DIR = Path(__file__).resolve().parents[1] / "assets"
MILK_KINSHIP_BANNER = {
    "source": str(CARD_ASSET_DIR / "card-banner-milk-kinship.png"),
    "cache_key": "card-banner-milk-kinship-v1",
    "alt": "奶龙和奶蛙举起奶亲已结的证书",
}
MILK_EGG_BANNER = {
    "source": str(CARD_ASSET_DIR / "card-banner-milk-egg.png"),
    "cache_key": "card-banner-milk-egg-v1",
    "alt": "奶龙和奶蛙戴着睡帽守护发光神秘奶蛋",
}
MILK_PLAN_BANNERS = {
    "usage": {
        "source": str(CARD_ASSET_DIR / "card-banner-milk-plan-usage.png"),
        "cache_key": "card-banner-milk-plan-usage-v1",
        "alt": "奶力 Plan 奶程序员余量横幅",
        "corner_radius": "0px",
        "transparent": True,
        "margin": "0px 0px -6px 0px",
    },
    "quote": {
        "source": str(CARD_ASSET_DIR / "card-banner-milk-plan-quote.png"),
        "cache_key": "card-banner-milk-plan-quote-v1",
        "alt": "奶力 Plan 奶鸡腿收款横幅",
        "corner_radius": "0px",
        "transparent": True,
        "margin": "0px 0px -6px 0px",
    },
    "paid": {
        "source": str(CARD_ASSET_DIR / "card-banner-milk-plan-paid.png"),
        "cache_key": "card-banner-milk-plan-paid-v1",
        "alt": "奶力 Plan 奶星星到账致谢横幅",
        "corner_radius": "0px",
        "transparent": True,
        "margin": "0px 0px -6px 0px",
    },
    "red_packet": {
        "source": str(CARD_ASSET_DIR / "card-banner-milk-red-packet.png"),
        "cache_key": "card-banner-milk-red-packet-v1",
        "alt": "奶力 Plan 奶鸡腿拼手气红包横幅",
        "corner_radius": "0px",
        "transparent": True,
        "margin": "0px 0px -6px 0px",
    },
    "shop": {
        "source": str(CARD_ASSET_DIR / "card-banner-milk-shop.png"),
        "cache_key": "card-banner-milk-shop-v1",
        "alt": "奶家小卖部奶汉堡与奶冰淇淋横幅",
        "corner_radius": "0px",
        "transparent": True,
        "margin": "0px 0px -6px 0px",
    },
    "christmas": {
        "source": str(CARD_ASSET_DIR / "card-banner-christmas.png"),
        "cache_key": "card-banner-christmas-v1",
        "alt": "奶家圣诞特别篇奶平安果与奶圣诞树横幅",
        "corner_radius": "0px",
        "transparent": True,
        "margin": "0px 0px -6px 0px",
    },
}
MILK_PLAN_QR_PATH = CARD_ASSET_DIR / "card-qr-milk-plan.png"
FREE_KINSHIP_ACCEPT_ACTION = "free_kinship_accept"
FREE_KINSHIP_REJECT_ACTION = "free_kinship_reject"
FREE_KINSHIP_CANCEL_ACTION = "free_kinship_cancel"
HATCH_MILK_EGG_ACTION = "hatch_milk_egg"
SILHOUETTE_GUESS_FIELD = "silhouette_guess_answer"
SILHOUETTE_REVEAL_ACTION = "silhouette_reveal"
SILHOUETTE_NEXT_ACTION = "silhouette_next"

DRIFT_BOTTLE_BANNERS = {
    "drift-bottle": {
        "source": str(CARD_ASSET_DIR / "card-banner-drift-bottle.png"),
        "cache_key": "card-banner-drift-bottle-v1",
        "alt": "奶龙趴在纸船上捞起一只漂流瓶",
    },
    "drift-bottle-naiwa": {
        "source": str(CARD_ASSET_DIR / "card-banner-drift-bottle-naiwa.png"),
        "cache_key": "card-banner-drift-bottle-naiwa-v1",
        "alt": "奶蛙坐在水盆里举起一只漂流瓶",
    },
}
CARD_BANNERS = {
    "nailong": {
        "source": str(CARD_ASSET_DIR / "nailong-card-banner.png"),
        "cache_key": "nailong-card-banner-v1",
        "alt": "奶龙奶家人横幅插画",
    },
    "naiwa": {
        "source": str(CARD_ASSET_DIR / "naiwa-card-banner.png"),
        "cache_key": "naiwa-card-banner-v1",
        "alt": "奶蛙奶家人横幅插画",
    },
    **{
        variant: {
            "source": str(CARD_ASSET_DIR / f"card-banner-{variant}.png"),
            "cache_key": f"card-banner-{variant}-v1",
            "alt": alt,
        }
        for variant, alt in {
            "nailong-portal": "奶龙从传送门探头挥手",
            "nailong-lotus": "奶龙躺在荷叶上翘脚",
            "nailong-drumstick": "奶龙举起一只大鸡腿",
            "naiwa-pilot": "奶蛙驾驶纸飞机飞船",
            "naiwa-laugh": "奶蛙拍桌大笑，奶杯弹起",
            "naiwa-umbrella": "奶蛙举着荷叶躲雨",
            "elevator": "奶龙、奶蛙和豆包挤电梯",
            "chicken-court": "豆包审鸡腿，奶龙奶蛙举证",
            "tentacle-band": "章鱼奶蛙伴奏，奶龙打奶瓶鼓",
            "synchronized-dance": "奶龙奶蛙和豆包跳同步舞",
            "ginkgo-harvest": "银杏树上长奶龙，奶蛙接住",
            "milk-audit": "西装豆包给奶蛙和奶龙验奶",
            "nailong-work": "奶龙抱鸡腿的工牌",
            "naiwa-work": "奶蛙托腮拿牛奶的工牌",
            "doubao-work": "豆包带笔电的工牌",
            "team-work": "奶龙、奶蛙和豆包的三人合照工牌",
        }.items()
    },
}

CARD_THEME_COLORS = {
    "wb_handdrawn_vibes_canvas": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(25,25,24,1)",
    },
    "wb_handdrawn_vibes_body": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(25,25,24,1)",
    },
    "wb_handdrawn_vibes_panel": {
        "light_mode": "rgba(255,255,246,1)",
        "dark_mode": "rgba(38,38,36,1)",
    },
    "wb_handdrawn_vibes_ink": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_muted": {
        "light_mode": "rgba(95,94,90,1)",
        "dark_mode": "rgba(184,181,173,1)",
    },
    "wb_handdrawn_vibes_secondary": {
        "light_mode": "rgba(221,214,200,1)",
        "dark_mode": "rgba(70,69,65,1)",
    },
    "wb_handdrawn_vibes_accent": {
        "light_mode": "rgba(173,222,255,1)",
        "dark_mode": "rgba(45,91,111,1)",
    },
    "wb_handdrawn_vibes_accent_2": {
        "light_mode": "rgba(254,197,84,1)",
        "dark_mode": "rgba(112,82,24,1)",
    },
    "wb_handdrawn_vibes_button": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(231,228,218,1)",
    },
    "wb_handdrawn_vibes_button_text": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(25,25,24,1)",
    },
    "wb_handdrawn_vibes_button_secondary": {
        "light_mode": "rgba(255,255,246,1)",
        "dark_mode": "rgba(38,38,36,1)",
    },
    "wb_handdrawn_vibes_button_secondary_text": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_icon_surface": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(38,38,36,1)",
    },
    "wb_handdrawn_vibes_icon_border": {
        "light_mode": "rgba(31,35,41,0.10)",
        "dark_mode": "rgba(242,240,234,0.14)",
    },
    "wb_handdrawn_vibes_on_canvas": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_body": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_panel": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_accent": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_accent_2": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
}


def choose_card_banner(variant: str | None = None) -> tuple[str, dict[str, str]]:
    if variant not in CARD_BANNERS:
        variant = secrets.choice(tuple(CARD_BANNERS))
    return variant, dict(CARD_BANNERS[variant])


def build_unified_card(
    title: str,
    elements: list[dict[str, Any]],
    *,
    summary: str,
    template: str | None = None,
    banner: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    """构建统一标准的飞书 Card 2.0 载荷，供新/迁移 Mod 与通用消息复用。"""
    body_elements: list[dict[str, Any]] = []
    if isinstance(banner, str) and banner:
        body_elements.append({
            "tag": "img",
            "img_key": banner,
            "scale_type": "fit_horizontal",
            "preview": True,
            "alt": {"tag": "plain_text", "content": title},
        })
    elif isinstance(banner, dict):
        if "tag" in banner:
            body_elements.append(dict(banner))
        elif isinstance(banner.get("img_key"), str) and banner["img_key"]:
            img_node: dict[str, Any] = {
                "tag": "img",
                "img_key": banner["img_key"],
                "scale_type": str(banner.get("scale_type", "fit_horizontal")),
                "preview": bool(banner.get("preview", True)),
                "alt": {"tag": "plain_text", "content": str(banner.get("alt") or title)},
            }
            for optional_key in ("corner_radius", "transparent", "margin"):
                if optional_key in banner:
                    img_node[optional_key] = banner[optional_key]
            body_elements.append(img_node)
    body_elements.extend(elements)

    header: dict[str, Any] = {
        "title": {"tag": "plain_text", "content": title},
    }
    if template:
        header["template"] = template

    return {
        "schema": "2.0",
        "config": {
            "enable_forward": True,
            "summary": {"content": summary},
        },
        "header": header,
        "body": {"elements": body_elements},
    }


def build_milk_name_image_request(open_id: str, milk_name: str) -> dict[str, Any]:
    """飞书富文本必须使用真实 open_id，不能使用业务层命名空间后的用户 ID。"""
    return {
        "zh_cn": {
            "title": "",
            "content": [[
                {"tag": "at", "user_id": open_id, "user_name": "神笔奶良"},
                {"tag": "text", "text": f" 请生成「{milk_name}」这个奶名的图片。"},
            ]],
        },
    }


def build_milk_kinship_card(
    inviter: str, newcomers: str, welcome: str, dialogue: tuple[str, str],
) -> dict[str, Any]:
    pairing = f"{inviter} × {newcomers}"
    nailong, naiwa = dialogue
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"结奶亲 · {pairing}"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "奶亲见证"},
        },
        "body": {"elements": [
            {"tag": "markdown", "text_size": "heading", "content": "**结奶亲啦！**"},
            {"tag": "div", "text": {"tag": "plain_text", "content": f"邀请人  {inviter}"}},
            {"tag": "div", "text": {"tag": "plain_text", "content": f"新奶友  {newcomers}"}},
            *([{"tag": "div", "text_size": "notation",
                "text": {"tag": "plain_text", "text_color": "grey", "content": welcome}}]
              if welcome else []),
            {"tag": "hr"},
            {"tag": "markdown", "content": f"**奶龙**　{nailong}"},
            {"tag": "markdown", "content": f"**奶蛙**　{naiwa}"},
        ]},
    }


def build_free_kinship_group_pending_card(
    *,
    bond_id: int,
    proposer_name: str,
    target_name: str,
    proposer_open_id: str | None = None,
    target_open_id: str | None = None,
) -> dict[str, Any]:
    """群内无按钮公告卡：防吃瓜群众乱点，确认按钮仅发往被邀请人私聊。"""
    lead, _ = pick_free_kinship_proposal(bond_id, proposer_name, target_name)
    proposer_tag = (
        f"<at id={proposer_open_id}></at>" if proposer_open_id else f"**{proposer_name}**"
    )
    target_tag = f"<at id={target_open_id}></at>" if target_open_id else f"**{target_name}**"
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"自由结奶亲 · {proposer_name} × {target_name}"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "1v1 自由结奶亲"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": f"💘 {proposer_tag} 向 {target_tag} 发起了 **1v1 自由奶亲** 申请！",
            },
            {"tag": "markdown", "content": lead},
            {
                "tag": "div",
                "text_size": "notation",
                "text": {
                    "tag": "plain_text",
                    "text_color": "grey",
                    "content": "确认按钮已悄悄发往对方私聊（防群友乱点抢婚），静候佳音～",
                },
            },
        ]},
    }


def build_free_kinship_proposer_dm_card(
    *,
    bond_id: int,
    target_name: str,
) -> dict[str, Any]:
    """私聊发给主动结奶亲发起人的互动应援卡，支持随时体面撤回。"""
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"求亲已发出 · 蹲守 {target_name} 回复中"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "💌 求亲已发出 · 奶龙替你蹲守"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": (
                    f"你向 **{target_name}** 递出的 1v1 自由奶亲申请已经悄悄送到 TA 私聊啦！"
                ),
            },
            {
                "tag": "markdown",
                "content": (
                    "🐸 奶蛙小声打气：放宽心先啃根鸡腿，对方一点「我愿意」，"
                    "我第一时间回来向你报喜并启动 24 小时产蛋倒计时！"
                ),
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "🏃 算了，撤回求亲"},
                "type": "default",
                "behaviors": [{
                    "type": "callback",
                    "value": {
                        "action": FREE_KINSHIP_CANCEL_ACTION,
                        "bond_id": bond_id,
                    },
                }],
            },
            {
                "tag": "div",
                "text_size": "notation",
                "text": {
                    "tag": "plain_text",
                    "text_color": "grey",
                    "content": "对方 24 小时内未回复将自动失效；对方表态前可随时撤回",
                },
            },
        ]},
    }


def build_free_kinship_cancelled_card(
    *,
    proposer_name: str,
    target_name: str,
) -> dict[str, Any]:
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"求亲已撤回 · {proposer_name} × {target_name}"[:60]}},
        "header": {
            "template": "grey",
            "title": {"tag": "plain_text", "content": "🏃 求亲已撤回"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": f"**{proposer_name}** 悄悄撤回了发给 **{target_name}** 的奶亲申请。",
            },
            {
                "tag": "markdown",
                "content": "奶龙把刚摆好的两根鸡腿默默收进自己兜里：「就当无事发生！」",
            },
        ]},
    }


def build_free_kinship_proposer_result_dm_card(
    *,
    bond_id: int,
    target_name: str,
    accepted: bool,
) -> dict[str, Any]:
    """对方同意或婉拒后，私聊给发起人的专属报喜/安慰互动卡。"""
    if accepted:
        lead, _ = pick_free_kinship_accept(bond_id, "", target_name)
        return {
            "schema": "2.0",
            "config": {"summary": {"content": f"🎉 成了！{target_name} 答应和你结奶亲了！"[:60]}},
            "header": {
                "template": "orange",
                "title": {"tag": "plain_text", "content": "🎉 求亲成功 · 双喜临门"},
            },
            "body": {"elements": [
                {
                    "tag": "markdown",
                    "content": f"好耶！**{target_name}** 已经点头答应和你结为 **1v1 自由奶亲**！",
                },
                {"tag": "markdown", "content": lead},
                {
                    "tag": "div",
                    "text_size": "notation",
                    "text": {
                        "tag": "plain_text",
                        "text_color": "grey",
                        "content": (
                            "🥚 第一颗神秘奶蛋将在 24 小时后直接送到这个私聊窗口，"
                            "随时可发「看奶蛋」查胎动"
                        ),
                    },
                },
            ]},
        }
    line = pick_free_kinship_reject(bond_id, "", target_name)
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"🍗 {target_name} 婉拒了你的求亲"[:60]}},
        "header": {
            "template": "grey",
            "title": {"tag": "plain_text", "content": "🍗 奶龙特供安慰鸡腿"},
        },
        "body": {"elements": [
            {"tag": "markdown", "content": f"**{target_name}** 刚刚婉拒了你的 1v1 自由奶亲申请。"},
            {"tag": "markdown", "content": line},
            {
                "tag": "div",
                "text_size": "notation",
                "text": {
                    "tag": "plain_text",
                    "text_color": "grey",
                    "content": "没关系，你目前仍是自由身，随时可以在群里再找下一位对眼的奶亲～",
                },
            },
        ]},
    }


def build_free_kinship_proposal_card(
    *,
    bond_id: int,
    proposer_name: str,
    target_name: str,
    proposer_open_id: str | None = None,
    target_open_id: str | None = None,
) -> dict[str, Any]:
    """1v1 双向自由结奶亲邀请卡（简洁无折叠 + 抽象文案 + 原生确认按钮）。"""
    lead, _ = pick_free_kinship_proposal(bond_id, proposer_name, target_name)
    proposer_tag = (
        f"<at id={proposer_open_id}></at>" if proposer_open_id else f"**{proposer_name}**"
    )
    target_tag = f"<at id={target_open_id}></at>" if target_open_id else f"**{target_name}**"
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"自由结奶亲 · {proposer_name} × {target_name}"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "1v1 自由结奶亲"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": f"{proposer_tag} 想和 {target_tag} 结为 **1v1 自由奶亲**",
            },
            {"tag": "markdown", "content": lead},
            {
                "tag": "column_set",
                "flex_mode": "none",
                "horizontal_spacing": "small",
                "columns": [
                    {
                        "tag": "column",
                        "width": "auto",
                        "elements": [{
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "💍 我愿意"},
                            "type": "primary",
                            "behaviors": [{
                                "type": "callback",
                                "value": {
                                    "action": FREE_KINSHIP_ACCEPT_ACTION,
                                    "bond_id": bond_id,
                                },
                            }],
                        }],
                    },
                    {
                        "tag": "column",
                        "width": "auto",
                        "elements": [{
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "🍗 先啃鸡腿"},
                            "type": "default",
                            "behaviors": [{
                                "type": "callback",
                                "value": {
                                    "action": FREE_KINSHIP_REJECT_ACTION,
                                    "bond_id": bond_id,
                                },
                            }],
                        }],
                    },
                ],
            },
            {
                "tag": "div",
                "text_size": "notation",
                "text": {
                    "tag": "plain_text",
                    "text_color": "grey",
                    "content": "请被邀请人自觉点击哦 · 结亲满 24h 机器人私聊送奶蛋",
                },
            },
        ]},
    }


def build_free_kinship_accepted_card(
    *,
    bond_id: int,
    user_a_name: str,
    user_b_name: str,
    user_a_open_id: str | None = None,
    user_b_open_id: str | None = None,
    dialogue: tuple[str, str],
) -> dict[str, Any]:
    """双向同意后的简洁抽象证婚卡。"""
    del bond_id
    nailong, naiwa = dialogue
    a_tag = f"<at id={user_a_open_id}></at>" if user_a_open_id else f"**{user_a_name}**"
    b_tag = f"<at id={user_b_open_id}></at>" if user_b_open_id else f"**{user_b_name}**"
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"奶亲礼成 · {user_a_name} × {user_b_name}"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "奶亲礼成 · 1v1 锁死"},
        },
        "body": {"elements": [
            {"tag": "markdown", "content": f"🎉 {a_tag} × {b_tag} 正式结为 **1v1 自由奶亲**！"},
            {"tag": "markdown", "content": f"**奶龙**　{nailong}\n**奶蛙**　{naiwa}"},
            {
                "tag": "div",
                "text_size": "notation",
                "text": {
                    "tag": "plain_text",
                    "text_color": "grey",
                    "content": "🥚 24h 后机器人将私聊两位送奶蛋，敲开同步解锁 108 位奶家族新成员",
                },
            },
        ]},
    }


def build_free_kinship_rejected_card(
    *,
    bond_id: int,
    user_a_name: str,
    user_b_name: str,
) -> dict[str, Any]:
    line = pick_free_kinship_reject(bond_id, user_a_name, user_b_name)
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"奶亲婉拒 · {user_a_name} × {user_b_name}"[:60]}},
        "header": {
            "template": "grey",
            "title": {"tag": "plain_text", "content": "好人卡已签收"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": f"**{user_a_name}** 向 **{user_b_name}** 的奶亲申请被优雅退回。",
            },
            {"tag": "markdown", "content": line},
        ]},
    }


def build_free_kinship_dissolved_card(
    *,
    bond_id: int,
    partner_name: str,
    operator_name: str,
) -> dict[str, Any]:
    line = pick_free_kinship_dissolve(bond_id, operator_name)
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"断奶亲 · {operator_name} × {partner_name}"[:60]}},
        "header": {
            "template": "grey",
            "title": {"tag": "plain_text", "content": "奶亲和离书"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": f"**{operator_name}** 与 **{partner_name}** 已体面解除 1v1 自由奶亲。",
            },
            {"tag": "markdown", "content": line},
        ]},
    }


def build_milk_egg_ready_card(
    *,
    egg_id: int,
    parent_a_name: str,
    parent_b_name: str,
    egg_flavor: str,
) -> dict[str, Any]:
    """私聊专用：24 小时产蛋就绪卡，清爽横幅 + 抽象蛋况 + 敲蛋按钮。"""
    return {
        "schema": "2.0",
        "config": {
            "summary": {
                "content": f"🥚 神秘奶蛋已就绪 · {parent_a_name} × {parent_b_name}"[:60],
            }
        },
        "header": {
            "template": "yellow",
            "title": {"tag": "plain_text", "content": "🥚 24 小时奶蛋已成熟"},
        },
        "body": {"elements": [
            {
                "tag": "markdown",
                "content": f"双亲：**{parent_a_name}** × **{parent_b_name}**\n🔍 {egg_flavor}",
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "🔨 敲开奶蛋，孵化奶家族成员"},
                "type": "primary",
                "behaviors": [{
                    "type": "callback",
                    "value": {
                        "action": HATCH_MILK_EGG_ACTION,
                        "egg_id": egg_id,
                    },
                }],
            },
            {
                "tag": "div",
                "text_size": "notation",
                "text": {
                    "tag": "plain_text",
                    "text_color": "grey",
                    "content": "任意一方敲开即可，双方同步解锁 108 位奶家族成员（私聊不打扰群）",
                },
            },
        ]},
    }


def build_milk_egg_waiting_card(
    *,
    bond_id: int,
    partner_name: str,
    remaining_text: str,
    remaining_minutes: int,
    hatched_names: list[str],
) -> dict[str, Any]:
    """私聊专用：简洁奶蛋保温箱倒计时卡。"""
    waiting_line = pick_milk_egg_waiting_line(bond_id, remaining_minutes)
    elements: list[dict[str, Any]] = [
        {
            "tag": "markdown",
            "content": f"1v1 奶亲：**{partner_name}**　·　距离产蛋还差 **{remaining_text}**",
        },
        {"tag": "markdown", "content": f"📡 {waiting_line}"},
    ]
    if hatched_names:
        elements.append({"tag": "markdown", "content": f"🍼 共同孵化：{'、'.join(hatched_names)}"})
    elements.append({
        "tag": "div",
        "text_size": "notation",
        "text": {
            "tag": "plain_text",
            "text_color": "grey",
            "content": "满 24h 后机器人会自动私聊发敲蛋卡",
        },
    })
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"🥚 奶蛋保温箱 · 还差 {remaining_text}"[:60]}},
        "header": {
            "template": "yellow",
            "title": {"tag": "plain_text", "content": "🥚 奶蛋保温箱"},
        },
        "body": {"elements": elements},
    }


def build_milk_egg_hatched_card(
    *,
    egg_id: int,
    character: str,
    series: str,
    rarity_label: str,
    blurb: str,
    parent_a_name: str,
    parent_b_name: str,
    hatcher_name: str,
    unlock_summary: str,
    portrait_image_key: str | None = None,
) -> dict[str, Any]:
    """私聊专用：简洁破壳出生证明卡（横幅 + 立绘 + 抽象文案 + 双亲进度）。"""
    del parent_a_name, parent_b_name
    hatch_line = pick_milk_egg_hatch_line(egg_id, character)
    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": f"💥 {hatch_line}"},
    ]
    if portrait_image_key:
        elements.append({
            "tag": "img",
            "img_key": portrait_image_key,
            "scale_type": "fit_horizontal",
            "preview": True,
            "alt": {"tag": "plain_text", "content": f"奶家族 · {character}"},
        })
    elements.extend([
        {"tag": "markdown", "content": f"**{character}**（{series} · {rarity_label}）\n{blurb}"},
        {"tag": "markdown", "content": unlock_summary},
        {
            "tag": "div",
            "text_size": "notation",
            "text": {
                "tag": "plain_text",
                "text_color": "grey",
                "content": f"由 {hatcher_name} 敲开 · 下颗奶蛋 24h 倒计时已开启",
            },
        },
    ])
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"🎉 奶蛋孵出【{character}】！双亲同步解锁"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": f"🎉 孵出了【{character}】"},
        },
        "body": {"elements": elements},
    }


def build_silhouette_card(
    *,
    round_id: int,
    series: str,
    rarity_label: str,
    image_key: str | None,
    state: str = "open",
    character: str = "",
    bio: str = "",
    attempts: tuple[str, ...] = (),
    initiator_label: str = "",
    initiator_open_id: str | None = None,
    winner_label: str = "",
    winner_open_id: str | None = None,
    score: int = 0,
    unlock_note: str = "",
    revealer_label: str = "",
    revealer_open_id: str | None = None,
) -> dict[str, Any]:
    """构建奶家族剪影猜猜看飞书 2.0 交互卡片（内置输入框 + 原地刷新 + 防误触）。"""
    elements: list[dict[str, Any]] = []
    if image_key:
        alt_text = (
            f"奶家族剪影 #{round_id}"
            if state == "open"
            else f"奶家族角色：{character}"
        )
        elements.append({
            "tag": "img",
            "img_key": image_key,
            "scale_type": "fit_horizontal",
            "preview": True,
            "alt": {"tag": "plain_text", "content": alt_text},
        })

    if state == "open":
        header_template = "yellow"
        header_title = f"奶家族剪影猜猜看 #{round_id}"
        summary_text = f"奶家族剪影猜猜看 #{round_id}（{series} · {rarity_label}）"
        initiator_line = ""
        if initiator_open_id or initiator_label:
            who = (
                f"<at id={initiator_open_id}></at>"
                if initiator_open_id
                else initiator_label
            )
            initiator_line = f"发起人：{who}\n"
        elements.append({
            "tag": "markdown",
            "content": (
                f"{initiator_line}"
                f"**线索**：{series} · {rarity_label}（共 {len(FAMILY_CHARACTERS)} 位成员）\n"
                "在下方输入框输入角色名即可抢答（支持 `奶幽灵` / `幽灵` / `幽灵奶`），"
                "答对 +1 分并自动解锁图鉴！"
            ),
        })
        if attempts:
            log_lines = "\n".join(f"· {line}" for line in attempts)
            elements.append({
                "tag": "markdown",
                "content": f"**本题抢答记录**\n{log_lines}",
                "text_size": "notation",
            })
        elements.append({
            "tag": "form",
            "name": f"silhouette_guess_form_{round_id}",
            "direction": "horizontal",
            "horizontal_spacing": "8px",
            "vertical_align": "center",
            "elements": [
                {
                    "tag": "input",
                    "name": SILHOUETTE_GUESS_FIELD,
                    "required": True,
                    "max_length": 24,
                    "width": "fill",
                    "placeholder": {
                        "tag": "plain_text",
                        "content": "输入角色名（如 奶幽灵 / 幽灵）",
                    },
                },
                {
                    "tag": "button",
                    "name": f"silhouette_guess_submit_{round_id}",
                    "form_action_type": "submit",
                    "type": "primary",
                    "text": {"tag": "plain_text", "content": "猜！"},
                },
            ],
        })
        elements.append({
            "tag": "button",
            "type": "default",
            "size": "small",
            "text": {"tag": "plain_text", "content": "公布本题答案"},
            "behaviors": [{
                "type": "callback",
                "value": {"action": SILHOUETTE_REVEAL_ACTION, "round_id": round_id},
            }],
        })
    elif state == "solved":
        header_template = "green"
        header_title = f"奶家族剪影猜猜看 #{round_id} · 已答出"
        summary_text = f"第 #{round_id} 题已被 {winner_label} 猜中：{character}"
        winner_tag = (
            f"<at id={winner_open_id}></at>（{winner_label}）"
            if winner_open_id
            else f"**{winner_label}**"
        )
        detail = (
            f"🎉 **答对者**：{winner_tag}\n"
            f"✨ **本题答案**：**【{character}】**（{series} · {rarity_label}）\n"
            f"🏆 剪影榜积分 +1（当前 **{score}** 分）"
        )
        if unlock_note:
            detail += f"\n{unlock_note.strip()}"
        if bio:
            detail += f"\n\n{bio}"
        detail += "\n\n发「@我 猜剪影」可开启下一题。"
        elements.append({"tag": "markdown", "content": detail})
        if attempts:
            log_lines = "\n".join(f"· {line}" for line in attempts)
            elements.append({
                "tag": "markdown",
                "content": f"**本题抢答记录**\n{log_lines}",
                "text_size": "notation",
            })
    else:
        header_template = "grey"
        header_title = f"奶家族剪影猜猜看 #{round_id} · 已揭晓"
        summary_text = f"第 #{round_id} 题答案已揭晓：{character}"
        revealer_tag = (
            f"<at id={revealer_open_id}></at>（{revealer_label}）"
            if revealer_open_id
            else (revealer_label or "群友")
        )
        detail = (
            f"🔍 **本题答案**：**【{character}】**（{series} · {rarity_label}）\n"
            f"由 {revealer_tag} 公布答案，本局无人得分。"
        )
        if bio:
            detail += f"\n\n{bio}"
        detail += "\n\n发「@我 猜剪影」可开启下一题。"
        elements.append({"tag": "markdown", "content": detail})
        if attempts:
            log_lines = "\n".join(f"· {line}" for line in attempts)
            elements.append({
                "tag": "markdown",
                "content": f"**本题抢答记录**\n{log_lines}",
                "text_size": "notation",
            })

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "default",
            "summary": {"content": summary_text},
        },
        "header": {
            "template": header_template,
            "title": {"tag": "plain_text", "content": header_title},
        },
        "body": {"elements": elements},
    }


def _theme_token(name: str) -> str:
    return f"wb_handdrawn_vibes_{name}"


def _theme_text(
    text: str,
    *,
    color: str = "on_canvas",
    size: str = "normal",
    bold: bool = False,
    align: str = "left",
    margin: str | None = None,
) -> dict[str, Any]:
    content = f"<font color='{_theme_token(color)}'>{text}</font>"
    if bold:
        content = f"**{content}**"
    node: dict[str, Any] = {
        "tag": "markdown",
        "content": content,
        "text_align": align,
        "text_size": size,
    }
    if margin:
        node["margin"] = margin
    return node


def _theme_pill(text: str) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "columns": [
            {
                "tag": "column",
                "width": "auto",
                "elements": [
                    {
                        "tag": "interactive_container",
                        "behaviors": [],
                        "width": "auto",
                        "height": "auto",
                        "corner_radius": "999px",
                        "has_border": True,
                        "border_color": _theme_token("icon_border"),
                        "background_style": _theme_token("panel"),
                        "padding": "3px 8px 3px 8px",
                        "horizontal_align": "center",
                        "disabled": False,
                        "elements": [
                            _theme_text(
                                text,
                                color="muted",
                                size="notation",
                                align="center",
                            )
                        ],
                    }
                ],
            }
        ],
    }


def _theme_highlights(items: list[tuple[str, str, str, str]]) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "bisect" if len(items) == 2 else "trisect",
        "horizontal_spacing": "8px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": _theme_token(background),
                "padding": "14px 12px 14px 12px",
                "horizontal_align": "left",
                "vertical_spacing": "0px",
                "elements": [
                    _theme_text(label, color=foreground, size="notation"),
                    _theme_text(
                        value,
                        color=foreground,
                        size="heading-2",
                        bold=True,
                        margin="4px 0px 0px 0px",
                    ),
                ],
            }
            for label, value, background, foreground in items
        ],
    }


def _theme_image(image_key: str, *, alt: str) -> dict[str, Any]:
    return {
        "tag": "img",
        "img_key": image_key,
        "alt": {"tag": "plain_text", "content": alt, "text_align": "left"},
        "preview": True,
        "transparent": False,
        "scale_type": "crop_center",
        "corner_radius": "16px",
    }


def _theme_panel(lines: list[tuple[str, str, bool]]) -> dict[str, Any]:
    return {
        "tag": "interactive_container",
        "behaviors": [],
        "background_style": _theme_token("panel"),
        "has_border": True,
        "border_color": _theme_token("icon_border"),
        "corner_radius": "14px",
        "padding": "12px 14px 12px 14px",
        "vertical_spacing": "0px",
        "disabled": False,
        "elements": [
            _theme_text(
                text,
                color=color,
                size="normal" if bold else "notation",
                bold=bold,
                margin="4px 0px 0px 0px" if index else None,
            )
            for index, (text, color, bold) in enumerate(lines)
        ],
    }


def _handdrawn_card(
    *,
    summary: str,
    pill: str,
    title: str,
    subtitle: str,
    elements: list[dict[str, Any]],
) -> dict[str, Any]:
    shell_elements = [
        _theme_pill(pill),
        _theme_text(title, size="heading", bold=True, margin="4px 0px 0px 0px"),
        _theme_text(subtitle, color="muted", size="notation", margin="2px 0px 8px 0px"),
        *elements,
    ]
    return {
        "schema": "2.0",
        "config": {
            "compact_width": False,
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {"color": CARD_THEME_COLORS},
        },
        "body": {
            "padding": "0px 0px 0px 0px",
            "elements": [
                {
                    "tag": "interactive_container",
                    "behaviors": [],
                    "background_style": _theme_token("canvas"),
                    "padding": "18px 18px 18px 18px",
                    "corner_radius": "0px",
                    "has_border": False,
                    "direction": "vertical",
                    "vertical_spacing": "10px",
                    "disabled": False,
                    "elements": shell_elements,
                }
            ],
        },
    }


def build_banner_reply_card(
    card: dict[str, Any],
    *,
    mention_open_id: str | None,
    banner_variant: str,
    collapsible: bool = True,
) -> dict[str, Any]:
    """把用户触发的飞书卡片统一成横幅、叠压标题和正文 @ 结构。"""
    result = deepcopy(card)
    body = dict(result.get("body") or {})
    original_elements = list(body.get("elements") or ())
    title: dict[str, Any] | None = None
    content_elements = original_elements

    header = result.pop("header", None)
    if isinstance(header, dict):
        header_title = header.get("title")
        title_text = header_title.get("content") if isinstance(header_title, dict) else None
        if isinstance(title_text, str) and title_text:
            title = {
                "tag": "markdown",
                "content": f"**{title_text}**",
                "text_align": "left",
                "text_size": "heading",
            }
    elif (
        original_elements
        and isinstance(original_elements[0], dict)
        and original_elements[0].get("tag") == "interactive_container"
    ):
        shell_elements = list(original_elements[0].get("elements") or ())
        if len(shell_elements) >= 2:
            title = shell_elements[1]
            content_elements = shell_elements[2:]

    if title is None:
        title = {
            "tag": "markdown",
            "content": "**奶家人**",
            "text_align": "left",
            "text_size": "heading",
        }

    summary = result.get("config", {}).get("summary", {}).get("content")
    if not isinstance(summary, str) or not summary:
        summary = "奶家人卡片"
    mention_elements = (
        [{
            "tag": "markdown",
            "content": f"<at id={mention_open_id}></at>",
            "text_align": "left",
        }]
        if mention_open_id
        else []
    )
    if collapsible:
        detail_elements: list[dict[str, Any]] = [
            {
                "tag": "markdown",
                "content": summary,
                "text_align": "left",
            },
            {
                "tag": "collapsible_panel",
                "expanded": False,
                "padding": "0px 0px 0px 0px",
                "margin": "8px 0px 0px 0px",
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": "查看详情",
                        "text_align": "left",
                    },
                    "expanded_title": {
                        "tag": "plain_text",
                        "content": "收起详情",
                        "text_align": "left",
                    },
                    "padding": "8px 0px 8px 0px",
                    "icon": {
                        "tag": "standard_icon",
                        "token": "down_outlined",
                        "color": "grey",
                    },
                    "icon_position": "right",
                    "icon_expanded_angle": -180,
                },
                "elements": content_elements,
            },
        ]
    else:
        detail_elements = list(content_elements)

    body["padding"] = "0px 0px 0px 0px"
    body["elements"] = [
        {
            "tag": "interactive_container",
            "behaviors": [],
            "has_border": False,
            "width": "fill",
            "height": "auto",
            "background_style": "default",
            "padding": "0px 12px 12px 12px",
            "elements": [
                {
                    "tag": "column_set",
                    "margin": "-50px 0px 50px 0px",
                    "flex_mode": "none",
                    "columns": [
                        {
                            "tag": "column",
                            "width": "weighted",
                            "weight": 1,
                            "elements": [title],
                        },
                        {
                            "tag": "column",
                            "width": "weighted",
                            "weight": 1,
                            "elements": [],
                        },
                    ],
                },
                *mention_elements,
                *detail_elements,
            ],
        }
    ]
    result["body"] = body
    if mention_open_id:
        def attach_mention(value: Any) -> None:
            if isinstance(value, dict):
                behaviors = value.get("behaviors")
                if isinstance(behaviors, list):
                    for behavior in behaviors:
                        if (
                            isinstance(behavior, dict)
                            and behavior.get("type") == "callback"
                            and isinstance(behavior.get("value"), dict)
                        ):
                            behavior["value"]["_mention_open_id"] = mention_open_id
                            behavior["value"]["_banner_variant"] = banner_variant
                for nested in value.values():
                    attach_mention(nested)
            elif isinstance(value, list):
                for nested in value:
                    attach_mention(nested)

        attach_mention(result)
    return result


def _milk_progress_chart(percent: int | float, *, accent: str) -> dict[str, Any]:
    """用 Card 2.0 原生图表画一条奶含量进度条。"""
    value = max(0.0, min(100.0, float(percent)))
    return {
        "tag": "chart",
        "height": "48px",
        "color_theme": "primary",
        "preview": False,
        "chart_spec": {
            "type": "bar",
            "background": "rgba(0,0,0,0)",
            "direction": "horizontal",
            "data": {
                "values": [
                    {"metric": "奶含量", "segment": "奶含量", "value": value},
                    {"metric": "奶含量", "segment": "剩余", "value": 100.0 - value},
                ]
            },
            "xField": "value",
            "yField": "metric",
            "seriesField": "segment",
            "stack": True,
            "color": [accent, "rgba(143,149,158,0.18)"],
            "bar": {"style": {"cornerRadius": 12}},
            "label": {"visible": False},
            "axes": [
                {"orient": "bottom", "visible": False, "min": 0, "max": 100},
                {"orient": "left", "visible": False},
            ],
            "legends": {"visible": False},
            "tooltip": {"visible": False},
            "padding": {"top": 2, "right": 0, "bottom": 2, "left": 0},
        },
    }


def build_daily_stats_card(
    stats: DailyStats,
    *,
    title: str = "今日含奶量",
    image_key: str | None = None,
) -> dict[str, Any]:
    percent = f"{stats.milk_percent}"
    summary = f"{title} {percent}%，共识别 {stats.total} 张"
    elements: list[dict[str, Any]] = [
        _theme_highlights(
            [
                ("今日含奶量", f"{percent}%", "accent_2", "on_accent_2"),
                ("今日奶图", f"{stats.milk} 张", "accent", "on_accent"),
            ]
        )
    ]
    if image_key:
        elements.append(_theme_image(image_key, alt="奶龙图鉴主视觉"))
    elements.extend(
        [
            _milk_progress_chart(float(stats.milk_percent), accent="#FEC554"),
            _theme_highlights(
                [
                    ("奶龙", str(stats.nailong), "accent_2", "on_accent_2"),
                    ("奶蛙", str(stats.naiwa), "accent", "on_accent"),
                    ("其他", str(stats.other), "panel", "on_panel"),
                ]
            ),
            _theme_panel(
                [
                    (f"今日新收录奶龙 {stats.new_nailong} 张", "muted", False),
                ]
            ),
        ]
    )
    return _handdrawn_card(
        summary=summary,
        pill="MILK DAILY",
        title=title,
        subtitle=f"今日共识别 {stats.total} 张图片或表情",
        elements=elements,
    )


def build_milk_fortune_card(
    fortune: MilkFortune,
    *,
    day: str,
    historical: bool = False,
    milk_name: str | None = None,
    quote_text: str | None = None,
    quote_source: str | None = None,
) -> dict[str, Any]:
    advice = {
        "tag": "column_set",
        "flex_mode": "bisect",
        "horizontal_spacing": "8px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": _theme_token(background),
                "padding": "12px 10px 12px 10px",
                "vertical_spacing": "0px",
                "elements": [
                    _theme_text(label, color=foreground, size="notation"),
                    _theme_text(
                        value,
                        color=foreground,
                        size="normal",
                        bold=True,
                        margin="4px 0px 0px 0px",
                    ),
                ],
            }
            for label, value, background, foreground in (
                ("宜", fortune.good, "accent", "on_accent"),
                ("忌", fortune.avoid, "panel", "on_panel"),
            )
        ],
    }
    detail_lines: list[tuple[str, str, bool]] = []
    if fortune.headline:
        detail_lines.append((fortune.headline, "on_panel", True))
    if fortune.message:
        detail_lines.append((f"签语：{fortune.message}", "on_panel", False))
    meta_parts: list[str] = []
    if fortune.keyword:
        meta_parts.append(f"关键词：{fortune.keyword}")
    if fortune.lucky_companion:
        meta_parts.append(f"守护奶家人：{fortune.lucky_companion}")
    if fortune.lucky_color:
        meta_parts.append(f"幸运色：{fortune.lucky_color}")
    if meta_parts:
        detail_lines.append((" · ".join(meta_parts), "on_panel", False))
    if fortune.mood:
        detail_lines.append((f"今日状态：{fortune.mood}", "on_panel", False))
    detail_lines.extend([
        (f"幸运物：{fortune.lucky_item}", "on_panel", False),
        (f"今日小事件：{fortune.daily_event}", "on_panel", False),
        ("已存入本群收藏册 · 同一天结果固定 · 仅供娱乐", "muted", False),
    ])
    return _handdrawn_card(
        summary=f"今日奶运 {fortune.score} 分，称号是{fortune.title}",
        pill=f"每日一签 · {fortune.character}",
        title=f"{'奶签回看' if historical else '今日奶运'}：{fortune.title}",
        subtitle=" · ".join(filter(None, (milk_name, day, fortune.set_name, fortune.face))),
        elements=[
            *([_theme_panel([
                (f"今日语录：{quote_text}", "on_panel", True),
                *([(quote_source, "muted", False)] if quote_source else []),
            ])] if quote_text and not historical else []),
            _theme_highlights(
                [
                    ("奶气值", str(fortune.score), "accent_2", "on_accent_2"),
                    ("接梗力", str(fortune.banter), "accent", "on_accent"),
                    (fortune.special_luck_label, str(fortune.special_luck), "panel", "on_panel"),
                ]
            ),
            advice,
            _theme_panel(detail_lines),
        ],
    )


def _correction_buttons(
    observation_id: int,
    *,
    image_key: str | None,
) -> dict[str, Any]:
    buttons: list[tuple[str, str, str, str]] = [
        ("奶龙", "nailong", "accent_2", "on_accent_2"),
        ("奶蛙", "naiwa", "accent", "on_accent"),
        ("其他", "other", "button", "button_text"),
    ]
    columns: list[dict[str, Any]] = []
    for text, label, background, foreground in buttons:
        value: dict[str, Any] = {
            "action": "correct_label",
            "observation_id": observation_id,
            "label": label,
        }
        if image_key:
            value["image_key"] = image_key
        columns.append(
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "elements": [
                    {
                        "tag": "interactive_container",
                        "behaviors": [{"type": "callback", "value": value}],
                        "background_style": _theme_token(background),
                        "has_border": True,
                        "border_color": _theme_token("icon_border"),
                        "corner_radius": "14px",
                        "padding": "10px 8px 10px 8px",
                        "horizontal_align": "center",
                        "disabled": False,
                        "confirm": {
                            "title": {"tag": "plain_text", "content": f"确认是{text}？"},
                            "text": {
                                "tag": "plain_text",
                                "content": "确认后会更新图鉴与后续统计。",
                            },
                        },
                        "elements": [
                            _theme_text(
                                text,
                                color=foreground,
                                size="normal",
                                bold=True,
                                align="center",
                            )
                        ],
                    }
                ],
            }
        )
    return {
        "tag": "column_set",
        "flex_mode": "trisect",
        "horizontal_spacing": "8px",
        "margin": "6px 0px 0px 0px",
        "columns": columns,
    }


def build_prediction_card(
    observation: ObservationRecord,
    prediction: Prediction,
    rarity: Rarity | None,
    *,
    image_key: str | None = None,
) -> dict[str, Any]:
    label = DISPLAY_LABELS.get(prediction.label, prediction.label)
    confidence = f"{prediction.confidence:.1%}"
    concentration = milk_concentration(prediction)

    if observation.asset.corrected:
        title = f"已确认是{DISPLAY_LABELS[observation.asset.label]}"
        conclusion = f"图鉴编号 #{observation.asset.id:04d}"
    elif not prediction.accepted:
        if is_milky_other(prediction):
            title = other_reaction(prediction)
            conclusion = f"识别结果暂不确定，最高候选是「{label}」，可能漏识别了奶龙或奶蛙"
        else:
            title = "识别结果暂不确定"
            conclusion = f"最高候选是「{label}」"
    elif prediction.label == "other":
        title = other_reaction(prediction)
        conclusion = (
            "识别结果：其他，可能漏识别了奶龙或奶蛙"
            if is_milky_other(prediction)
            else "识别结果：其他，这张图不像奶龙或奶蛙"
        )
    else:
        title = f"识别结果：{label}"
        conclusion = f"这是一张{label}图"

    summary = f"{title}，置信度 {confidence}，奶含量 {concentration}%"
    elements: list[dict[str, Any]] = [
        _theme_highlights(
            [
                ("模型置信度", confidence, "accent", "on_accent"),
                ("奶含量", f"{concentration}%", "accent_2", "on_accent_2"),
            ]
        ),
    ]
    if image_key:
        elements.append(_theme_image(image_key, alt="本次识别的图片"))
    elements.extend(
        [
            _theme_panel([(conclusion, "on_panel", True)]),
            _milk_progress_chart(concentration, accent="#FEC554"),
        ]
    )
    if rarity is not None:
        elements.append(
            _theme_panel(
                [
                    (f"稀有度：{rarity.stars_text} {rarity.name}", "on_panel", True),
                    (f"{rarity.note} · 群里出现过 {rarity.seen_count} 次", "muted", False),
                ]
            )
        )
    if not observation.asset.corrected:
        elements.extend(
            [
                _theme_text("识别不对？点一下直接纠正", color="muted", size="notation"),
                _correction_buttons(observation.id, image_key=image_key),
            ]
        )
    return _handdrawn_card(
        summary=summary,
        pill="AI 识别",
        title=title,
        subtitle=f"置信度 {confidence} · 奶含量 {concentration}%",
        elements=elements,
    )


def build_correction_confirmation_card(
    observation: ObservationRecord,
    rarity: Rarity | None,
    *,
    image_key: str | None = None,
) -> dict[str, Any]:
    label = DISPLAY_LABELS[observation.asset.label]
    elements: list[dict[str, Any]] = [
        _theme_highlights(
            [
                ("确认分类", label, "accent_2", "on_accent_2"),
                ("图鉴编号", f"#{observation.asset.id:04d}", "accent", "on_accent"),
            ]
        )
    ]
    if image_key:
        elements.append(_theme_image(image_key, alt=f"已确认是{label}的图片"))
    if rarity is not None:
        elements.append(
            _theme_panel(
                [
                    (f"稀有度：{rarity.stars_text} {rarity.name}", "on_panel", True),
                    (f"{rarity.note} · 群里出现过 {rarity.seen_count} 次", "muted", False),
                ]
            )
        )
    elements.append(
        _theme_panel(
            [
                ("人工校正已生效", "on_panel", True),
                ("后续识别、图鉴和统计会使用新分类。", "muted", False),
            ]
        )
    )
    return _handdrawn_card(
        summary=f"图鉴 #{observation.asset.id:04d} 已确认是{label}",
        pill="已确认",
        title=f"已确认：{label}",
        subtitle=f"图鉴 #{observation.asset.id:04d} · 分类已更新",
        elements=elements,
    )


def build_catalog_post(
    assets: list[AssetRecord],
    image_keys: list[str],
    stats: CatalogStats,
) -> dict[str, Any]:
    if len(assets) != len(image_keys):
        raise ValueError("Catalog assets and image keys must have the same length")

    rows: list[list[dict[str, str]]] = [
        [{"tag": "text", "text": format_catalog_caption(stats, len(assets))}]
    ]
    for asset, image_key in zip(assets, image_keys, strict=True):
        display_label = DISPLAY_LABELS[asset.label]
        rows.append([{"tag": "img", "image_key": image_key}])
        caption = f"#{asset.id:04d} · {display_label} · 出现 {asset.seen_count} 次"
        # 有首发人署名的新图才加这一句；老库存量图没有署名，保持原样不加。
        if asset.discoverer_name:
            caption += f" · 首发：{asset.discoverer_name}"
        rows.append([{"tag": "text", "text": caption}])
    return {"zh_cn": {"title": "奶龙图鉴", "content": rows}}


__all__ = [
    "CARD_ASSET_DIR",
    "CARD_BANNERS",
    "CARD_THEME_COLORS",
    "DRIFT_BOTTLE_BANNERS",
    "FREE_KINSHIP_ACCEPT_ACTION",
    "FREE_KINSHIP_CANCEL_ACTION",
    "FREE_KINSHIP_REJECT_ACTION",
    "HATCH_MILK_EGG_ACTION",
    "MILK_EGG_BANNER",
    "MILK_KINSHIP_BANNER",
    "MILK_PLAN_BANNERS",
    "MILK_PLAN_QR_PATH",
    "SILHOUETTE_GUESS_FIELD",
    "SILHOUETTE_NEXT_ACTION",
    "SILHOUETTE_REVEAL_ACTION",
    "_correction_buttons",
    "_handdrawn_card",
    "_milk_progress_chart",
    "_theme_highlights",
    "_theme_image",
    "_theme_panel",
    "_theme_pill",
    "_theme_text",
    "_theme_token",
    "build_banner_reply_card",
    "build_catalog_post",
    "build_correction_confirmation_card",
    "build_daily_stats_card",
    "build_free_kinship_accepted_card",
    "build_free_kinship_cancelled_card",
    "build_free_kinship_dissolved_card",
    "build_free_kinship_group_pending_card",
    "build_free_kinship_proposal_card",
    "build_free_kinship_proposer_dm_card",
    "build_free_kinship_proposer_result_dm_card",
    "build_free_kinship_rejected_card",
    "build_milk_egg_hatched_card",
    "build_milk_egg_ready_card",
    "build_milk_egg_waiting_card",
    "build_milk_fortune_card",
    "build_milk_kinship_card",
    "build_milk_name_image_request",
    "build_prediction_card",
    "build_silhouette_card",
    "build_unified_card",
    "choose_card_banner",
]
