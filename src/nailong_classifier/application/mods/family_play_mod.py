"""奶家族玩法套件 Mod：彩蛋、自由结奶亲与孵蛋、图鉴、盲盒、剪影猜猜看、大乱斗、群聊入典。"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time as time_module
from collections import deque
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...domain.hall_of_fame import (
    parse_hall_of_fame_command,
    pick_hall_of_fame_roast,
)
from ...domain.milk_brawl import run_milk_brawl
from ...domain.milk_family import (
    FAMILY_CHARACTERS,
    FAMILY_EASTER_EGG_META,
    FAMILY_SERIES_MAP,
    describe_family_character,
    family_character_rarity,
    family_character_series,
    match_family_character_guess,
    match_family_easter_egg_trigger,
)
from ...domain.milk_kinship import (
    pick_free_kinship_accept,
    pick_free_kinship_dissolve,
    pick_free_kinship_proposal,
    pick_free_kinship_reject,
    pick_milk_egg_hatch_line,
    pick_milk_egg_waiting_line,
    pick_milk_kinship_dialogue,
)
from ...imaging.milk_play import (
    DEFAULT_MILK_FAMILY_DIR,
    render_brawl_vs_banner,
    render_family_album_wall,
    render_hall_of_fame_poster,
    render_silhouette_puzzle,
)
from ..context import MessageContext, target_mentions
from ..features.base import Workload
from ..response import ResponsePlan
from .base import BaseBotMod, CardActionHandler, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

# ---- Card action & form field constants ----
FREE_KINSHIP_ACCEPT_ACTION = "free_kinship_accept"
FREE_KINSHIP_REJECT_ACTION = "free_kinship_reject"
FREE_KINSHIP_CANCEL_ACTION = "free_kinship_cancel"
HATCH_MILK_EGG_ACTION = "hatch_milk_egg"

SILHOUETTE_GUESS_FIELD = "silhouette_guess_answer"
SILHOUETTE_REVEAL_ACTION = "silhouette_reveal"
SILHOUETTE_NEXT_ACTION = "silhouette_next"

_DEFAULT_ASSET_DIR = DEFAULT_MILK_FAMILY_DIR.parent


# ---- Command parsers ----
def _strip_mention_tokens(text: str, context_or_message: Any) -> str:
    """清除飞书 @_user_N 占位符与 @昵称 文本，只保留指令后的纯参数内容。"""
    cleaned = re.sub(r"@_user_\d+", "", text)
    sources: list[Any] = [context_or_message]
    if isinstance(context_or_message, MessageContext):
        legacy = context_or_message.metadata.get("legacy_message")
        if legacy is not None:
            sources.append(legacy)
    for src in sources:
        for mention in getattr(src, "mentions", ()) or ():
            key = getattr(mention, "key", None)
            if key:
                cleaned = cleaned.replace(key, "")
            name = getattr(mention, "name", None)
            if name:
                cleaned = cleaned.replace(f"@{name}", "")
    return cleaned.strip()


def parse_milk_family_album_command(text: str) -> tuple[str, str] | None:
    stripped = text.strip()
    if stripped in {"奶家族图鉴", "我的奶家族", "盲盒图鉴", "图鉴收集册", "奶家族收集册"}:
        return ("album", "")
    if stripped in {"图鉴榜", "奶家族榜", "盲盒榜", "收集榜"}:
        return ("board", "")
    gift_match = re.fullmatch(
        r"(?:送盲盒|赠送盲盒|送奶家族)(?:(?:[\s：:]+|(?=@))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if gift_match:
        return ("gift", (gift_match.group(1) or "").strip())
    return None


def parse_silhouette_command(text: str) -> str | None:
    stripped = text.strip()
    if stripped in {"猜剪影", "剪影猜猜看", "剪影猜奶家族", "剪影猜角色", "来局剪影"}:
        return "start"
    if stripped in {"公布剪影答案", "揭晓剪影", "剪影答案", "公布剪影"}:
        return "reveal"
    if stripped in {"剪影榜", "猜剪影榜", "剪影排行"}:
        return "board"
    return None


def parse_milk_brawl_command(text: str) -> tuple[str, str] | None:
    stripped = text.strip()
    if stripped in {"鸡腿榜", "大乱斗榜", "决斗榜", "鸡腿富豪榜", "乱斗榜"}:
        return ("board", "")
    match = re.fullmatch(
        r"(?:(?:@\S+\s+)*)(?:奶家族大乱斗|大乱斗|决斗|抢鸡腿|打一架|PK|pk)(?:(?:[\s：:]+|(?=@))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if match:
        return ("brawl", (match.group(1) or "").strip())
    return None


def parse_free_kinship_command(text: str) -> tuple[str, str] | None:
    """解析 1v1 自由结奶亲、断奶亲、看奶蛋/孵奶蛋指令（兼容飞书各种 @ 提及前缀与口语写法）。"""
    stripped = re.sub(r"@_user_\d+", "", text)
    stripped = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", stripped).strip()
    if not stripped:
        return None
    compact = re.sub(r"[\s！!。？?~～，,：:]+", "", stripped)
    if compact in {"断奶亲", "解除奶亲", "和离", "奶亲和离", "取消奶亲"} or (
        len(stripped) <= 30 and re.search(r"(?:断奶亲|解除奶亲|奶亲和离|取消奶亲)", stripped)
    ):
        return ("dissolve", "")
    if compact in {
        "孵蛋", "孵奶蛋", "敲奶蛋", "敲蛋", "看奶蛋", "我的奶蛋",
        "奶蛋", "我的奶亲", "奶亲状态", "查奶亲", "奶蛋状态",
    } or (
        len(stripped) <= 30
        and re.search(
            r"(?:孵奶蛋|敲奶蛋|看奶蛋|我的奶蛋|我的奶亲|奶亲状态|查奶亲|奶蛋状态)",
            stripped,
        )
    ):
        return ("egg", "")
    propose_match = re.search(
        r"(?:结奶亲|求奶亲|自由结奶亲|结为奶亲)(?:[\s：:]*(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if propose_match and len(stripped) <= 80:
        return ("propose", (propose_match.group(1) or "").strip())
    return None


# ---- Shared formatting & card builders ----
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


def _format_egg_remaining(next_egg_at: str | None, now: datetime) -> tuple[str, int]:
    if not next_egg_at:
        return "24 小时 0 分钟", 24 * 60
    target = datetime.fromisoformat(next_egg_at)
    delta_sec = max(0, int((target - now).total_seconds()))
    minutes = (delta_sec + 59) // 60
    hours, mins = divmod(minutes, 60)
    if hours > 0:
        return f"{hours} 小时 {mins} 分钟", minutes
    return f"{mins} 分钟", minutes


def _format_silhouette_unlock_note(character: str, unlock: Any) -> str:
    if unlock is None:
        return ""
    if unlock.is_group_first:
        return (
            f"🏆 全群首发！✨ 首次解锁【{character}】"
            f"（图鉴 {unlock.unlocked_total}/{unlock.total_characters}）"
        )
    if unlock.is_first_time:
        return (
            f"✨ 首次解锁【{character}】！"
            f"（图鉴 {unlock.unlocked_total}/{unlock.total_characters}）"
        )
    return (
        f"♻️ 重复款（现持有 {unlock.draw_count} 只 · "
        f"图鉴 {unlock.unlocked_total}/{unlock.total_characters}）"
    )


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
                    "content": (
                        f"好耶！**{target_name}** 已经点头答应和你结为 **1v1 自由奶亲**！"
                    ),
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
    _ = bond_id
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
    _ = (parent_a_name, parent_b_name)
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


# ---- Runtime adapter helpers ----
def _asset_dir(runtime: BotRuntime) -> Path:
    return runtime.asset_dir if runtime.asset_dir is not None else _DEFAULT_ASSET_DIR


def _milk_family_dir(runtime: BotRuntime) -> Path:
    return _asset_dir(runtime) / "milk-family"


def _raw_user_open_id(runtime: BotRuntime, user_id: str | None) -> str | None:
    if not user_id:
        return None
    scope = getattr(runtime.channel, "scope", None)
    raw_fn = getattr(scope, "raw", None)
    if callable(raw_fn):
        try:
            return raw_fn("user", user_id)
        except ValueError:
            return None
    return None


def _mentioned_users_from_context(
    context: MessageContext,
    runtime: BotRuntime | None = None,
) -> list[tuple[str, str | None]]:
    legacy = context.metadata.get("legacy_message")
    if runtime is not None and legacy is not None:
        helper = runtime.helper("mentioned_user_ids")
        if callable(helper):
            return list(helper(legacy, body_text=context.text))
    users: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    for mention in target_mentions(context):
        if mention.user_id and mention.user_id not in seen:
            seen.add(mention.user_id)
            users.append((mention.user_id, mention.name))
    return users


def _kinship_banner(runtime: BotRuntime) -> dict[str, str]:
    custom = runtime.helper("milk_kinship_banner") or runtime.banner("milk_kinship")
    if isinstance(custom, Mapping):
        return dict(custom)
    return {
        "source": str(_asset_dir(runtime) / "card-banner-milk-kinship.png"),
        "cache_key": "card-banner-milk-kinship-v1",
        "alt": "奶龙和奶蛙举起奶亲已结的证书",
    }


def _egg_banner(runtime: BotRuntime) -> dict[str, str]:
    custom = runtime.helper("milk_egg_banner") or runtime.banner("milk_egg")
    if isinstance(custom, Mapping):
        return dict(custom)
    return {
        "source": str(_asset_dir(runtime) / "card-banner-milk-egg.png"),
        "cache_key": "card-banner-milk-egg-v1",
        "alt": "奶龙和奶蛙戴着睡帽守护发光神秘奶蛋",
    }


def _wrap_banner_card_for_update(
    runtime: BotRuntime,
    card: dict[str, Any],
    *,
    banner_variant: str,
    banner: Mapping[str, str],
) -> dict[str, Any]:
    if runtime.platform != "feishu":
        return card
    builder = runtime.helper("build_banner_reply_card")
    built_card = (
        builder(
            card,
            mention_open_id=None,
            banner_variant=banner_variant,
            collapsible=False,
        )
        if callable(builder)
        else card
    )
    return {
        "card": built_card,
        "card_banner": dict(banner),
    }


async def _reply_text(
    context: MessageContext,
    runtime: BotRuntime,
    text: str,
) -> Any:
    target = context.metadata.get("legacy_message") or context
    if runtime.reply is not None:
        return await runtime.reply(target, text)
    return await runtime.send_message(
        context.chat_id,
        {"text": text},
        {"reply_to": context.message_id},
    )


async def _reply_card(
    context: MessageContext,
    runtime: BotRuntime,
    card: dict[str, Any],
    fallback_text: str,
    *,
    card_banner_override: tuple[str, dict[str, str]] | None = None,
    collapsible: bool = True,
) -> Any:
    target = context.metadata.get("legacy_message") or context
    if runtime.reply_card is not None:
        return await runtime.reply_card(
            target,
            card,
            fallback_text,
            card_banner_override=card_banner_override,
            collapsible=collapsible,
        )
    is_feishu = runtime.platform == "feishu"
    content: dict[str, Any] = {"card": card, "fallback_text": fallback_text}
    if is_feishu and card_banner_override is not None:
        content["card_banner"] = card_banner_override[1]
    options = None if is_feishu else {"reply_to": context.message_id}
    return await runtime.send_message(context.chat_id, content, options)


async def _reply_image(
    context: MessageContext,
    runtime: BotRuntime,
    source: bytes | Path,
    caption: str,
    *,
    as_card_on_feishu: bool = False,
    alt: str = "图片",
) -> Any:
    target = context.metadata.get("legacy_message") or context
    if runtime.reply_image is not None:
        return await runtime.reply_image(
            target,
            source,
            caption,
            as_card_on_feishu=as_card_on_feishu,
            alt=alt,
        )
    image_source = source if isinstance(source, bytes) else str(source)
    image_payload: dict[str, Any] = {"source": image_source}
    if as_card_on_feishu and runtime.platform == "feishu":
        image_payload["presentation"] = "card"
        image_payload["alt"] = alt
    return await runtime.send_message(
        context.chat_id,
        {"image": image_payload, "caption": caption},
        {"reply_to": context.message_id},
    )


async def _upload_character_portrait_key(
    runtime: BotRuntime,
    character: str,
) -> str | None:
    uploader = getattr(runtime.channel, "upload_card_image", None)
    if not callable(uploader):
        return None
    portrait_path = _milk_family_dir(runtime) / f"{character}.png"
    if not portrait_path.is_file():
        return None
    return await uploader(
        portrait_path,
        cache_key=f"milk-family-portrait:{character}",
    )


async def _send_milk_egg_dm(
    runtime: BotRuntime,
    open_id: str,
    card: dict[str, Any],
    fallback_text: str,
    *,
    banner_variant: str = "milk-egg",
    banner: dict[str, str] | None = None,
) -> Any:
    dm_helper = runtime.helper("send_milk_egg_dm")
    if callable(dm_helper):
        return await dm_helper(
            open_id,
            card,
            fallback_text,
            banner_variant=banner_variant,
            banner=banner,
        )
    sender = getattr(runtime.channel, "send_to_user", None)
    if not callable(sender) or not open_id:
        return type("_DMResult", (), {"success": False, "error": "dm_not_supported"})()
    payload: dict[str, Any] = {"fallback_text": fallback_text}
    if runtime.platform == "feishu":
        builder = runtime.helper("build_banner_reply_card")
        payload["card"] = (
            builder(
                card,
                mention_open_id=None,
                banner_variant=banner_variant,
                collapsible=False,
            )
            if callable(builder)
            else card
        )
        payload["card_banner"] = banner or _egg_banner(runtime)
    else:
        payload["card"] = card
    return await sender(open_id, payload)


# ---- Mod 1: FamilyEasterEggMod ----
class FamilyEasterEggMod(BaseBotMod):
    """奶家族限定隐藏彩蛋解锁 Mod。"""

    spec = ModSpec(
        mod_id="milk_family_easter_egg",
        name="奶家族隐藏彩蛋",
        category="游戏",
        priority=9_974,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="🎁 奶家族隐藏彩蛋（口令触发）",
                description="说出限定节日或暗号口令可触发隐藏奶家族角色，点亮限定图鉴格并可在大乱斗中派它出战。",
                examples=("奶露营灯", "奶平安果"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("隐藏彩蛋", "奶露营灯", "奶平安果", "字节新年礼盒", "TD2", "圣诞彩蛋"),
            description="触发奶家族限定隐藏彩蛋角色并解锁限定图鉴",
            example="奶露营灯",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        if not addressed:
            return False
        text = context.text
        stripped = _strip_mention_tokens(text, context)
        return bool(
            match_family_easter_egg_trigger(text) is not None
            and parse_free_kinship_command(stripped) is None
            and parse_free_kinship_command(text) is None
            and parse_milk_family_album_command(text) is None
            and parse_milk_brawl_command(text) is None
            and parse_hall_of_fame_command(text) is None
        )

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        character = match_family_easter_egg_trigger(context.text)
        if not character:
            return ResponsePlan()
        owner_label, _ = await runtime.resolve_user_label(context.sender_id, context.sender_name)
        existing_album = await runtime.run_blocking(
            runtime.store.milk_family_album,
            chat_id=context.chat_id,
            user_id=context.sender_id,
        )
        already_owned = existing_album.get(character, 0) > 0
        total_members = len(FAMILY_CHARACTERS)
        if not already_owned:
            unlock = await runtime.run_blocking(
                runtime.store.record_milk_family_unlock,
                chat_id=context.chat_id,
                user_id=context.sender_id,
                character=character,
                display_name=owner_label,
                source="easter_egg",
            )
            if unlock.is_group_first:
                unlock_badge = (
                    f"🏆 全群首位发现彩蛋！✨ 已点亮限定图鉴【{character}】"
                    f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
                )
            else:
                unlock_badge = (
                    f"✨ 彩蛋解锁成功！已收录【{character}】"
                    f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
                )
        else:
            unlocked_count = sum(1 for c in FAMILY_CHARACTERS if existing_album.get(c, 0) > 0)
            unlock_badge = (
                f"✨ 你已经解锁过这枚限定彩蛋啦！（当前持有 {existing_album[character]} 只 · "
                f"图鉴 {unlocked_count}/{total_members}）"
            )

        blurb = describe_family_character(character)
        _, rarity_label = family_character_rarity(character)
        series = family_character_series(character)
        egg_meta = FAMILY_EASTER_EGG_META.get(character, {})
        edition = egg_meta.get("edition", "节日限定")
        skill_hint = egg_meta.get("skill_hint", "专属彩蛋技能")
        caption = (
            f"🎁 触发隐藏彩蛋！\n"
            f"你发现了{edition}奶蛙：【{character}】（{series} · {rarity_label}）\n"
            f"{unlock_badge}\n"
            f"{blurb}\n"
            f"提示：大乱斗可发「大乱斗 @群友 {character}」派它出战，发动「{skill_hint}」！"
        )
        image = _milk_family_dir(runtime) / f"{character}.png"
        if runtime.platform == "feishu":
            elements: list[dict[str, Any]] = []
            if image.is_file():
                image_key = await runtime.upload_feishu_card_image(image.read_bytes())
                if image_key:
                    elements.append(_theme_image(image_key, alt=f"隐藏彩蛋：{character}"))
            elements.extend([
                {
                    "tag": "markdown",
                    "content": f"🎁 隐藏彩蛋：**{character}**（{series} · {rarity_label}）",
                    "text_size": "heading",
                },
                {"tag": "markdown", "content": unlock_badge},
                {"tag": "markdown", "content": blurb},
                {
                    "tag": "markdown",
                    "content": (
                        f"发「奶家族图鉴」查看已点亮的限定彩蛋格 · "
                        f"发「大乱斗 @群友 {character}」可派它亮出「{skill_hint}」！"
                    ),
                },
            ])
            card = {
                "schema": "2.0",
                "config": {
                    "summary": {"content": f"🎁 触发隐藏彩蛋：{character}（{edition}）"}
                },
                "header": {
                    "template": "red",
                    "title": {"tag": "plain_text", "content": f"隐藏彩蛋 · {edition}"},
                },
                "body": {"elements": elements},
            }
            await _reply_card(context, runtime, card, caption)
        elif image.is_file():
            await _reply_image(context, runtime, image, caption)
        else:
            await _reply_text(context, runtime, caption)
        return ResponsePlan(handled=True)


# ---- Mod 2: FreeKinshipMod ----
class FreeKinshipMod(BaseBotMod):
    """1v1 双向自由结奶亲、断奶亲、24h 私聊送奶蛋与敲蛋孵化 Mod。"""

    spec = ModSpec(
        mod_id="free_milk_kinship",
        name="1v1 自由结奶亲",
        category="游戏",
        priority=9_973,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="结奶亲 @群友 / 断奶亲 / 孵奶蛋 / 看奶蛋",
                description=(
                    "1v1 双向自由结奶亲，双方同意后每满 24 小时机器人私聊送神秘奶蛋，"
                    "敲开同步解锁奶家族成员。"
                ),
                examples=("结奶亲 @群友", "看奶蛋", "孵奶蛋", "断奶亲"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "结奶亲", "求奶亲", "自由结奶亲", "断奶亲", "和离",
                "孵奶蛋", "孵蛋", "看奶蛋", "我的奶亲",
            ),
            description="1v1 双向自由结奶亲、解除奶亲、查看奶蛋保温箱倒计时或私聊敲蛋孵化",
            example="结奶亲 @群友",
        ),
    )

    @property
    def card_actions(self) -> Mapping[str, CardActionHandler]:
        return {
            FREE_KINSHIP_ACCEPT_ACTION: self._handle_respond_card,
            FREE_KINSHIP_REJECT_ACTION: self._handle_respond_card,
            FREE_KINSHIP_CANCEL_ACTION: self._handle_cancel_card,
            HATCH_MILK_EGG_ACTION: self._handle_hatch_egg_card,
        }

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        if not addressed:
            return False
        return bool(
            parse_free_kinship_command(_strip_mention_tokens(context.text, context)) is not None
            or parse_free_kinship_command(context.text) is not None
        )

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        parsed_kinship = parse_free_kinship_command(_strip_mention_tokens(context.text, context))
        if parsed_kinship is None:
            parsed_kinship = parse_free_kinship_command(context.text)
        if parsed_kinship is None:
            return ResponsePlan()
        sub_cmd, _ = parsed_kinship
        sender_label, _ = await runtime.resolve_user_label(context.sender_id, context.sender_name)
        sender_open_id = _raw_user_open_id(runtime, context.sender_id) or ""
        kinship_banner = _kinship_banner(runtime)
        egg_banner = _egg_banner(runtime)

        if sub_cmd == "propose":
            if context.chat_type == "p2p":
                await _reply_text(
                    context,
                    runtime,
                    "结奶亲需要在群里 @机器人 并 @你心仪的群友一起见证哦！"
                    "例如：「@机器人 结奶亲 @某人」",
                )
                return ResponsePlan(handled=True)
            targets = _mentioned_users_from_context(context, runtime)
            if not targets:
                await _reply_text(
                    context,
                    runtime,
                    "请 @ 一位对眼的群友再发起 1v1 结奶亲哦～例如：「@机器人 结奶亲 @某人」",
                )
                return ResponsePlan(handled=True)
            target_id, target_raw_name = targets[0]
            target_label, _ = await runtime.resolve_user_label(target_id, target_raw_name)
            target_open_id = _raw_user_open_id(runtime, target_id) or ""
            bond, status = await runtime.run_blocking(
                runtime.store.propose_free_kinship,
                chat_id=context.chat_id,
                proposer_id=context.sender_id,
                proposer_open_id=sender_open_id,
                proposer_name=sender_label,
                target_id=target_id,
                target_open_id=target_open_id,
                target_name=target_label,
            )
            if status == "self":
                await _reply_text(
                    context,
                    runtime,
                    "奶龙扶了扶眼镜：自己跟自己结奶亲是生不出奶蛋的，快去群里找位对眼的搭子！",
                )
                return ResponsePlan(handled=True)
            if status == "proposer_busy" and bond is not None:
                partner = (
                    bond.user_b_name
                    if bond.user_a_hash == runtime.store.identity_hash(context.sender_id)
                    else bond.user_a_name
                )
                await _reply_text(
                    context,
                    runtime,
                    f"奶山泊严禁重婚！你当前已经和「{partner}」是 1v1 自由奶亲了，"
                    "想换人请先发送「断奶亲」。",
                )
                return ResponsePlan(handled=True)
            if status == "target_busy" and bond is not None:
                await _reply_text(
                    context,
                    runtime,
                    f"晚了一步！{target_label} 已经名花有奶、锁死 1v1 自由奶亲啦，"
                    "看看群里其他有缘人吧～",
                )
                return ResponsePlan(handled=True)
            if status == "already_pending" and bond is not None:
                await _reply_text(
                    context,
                    runtime,
                    f"你和 {target_label} 之间已经有一张热乎乎的求亲卡片在等回复啦，"
                    "快催对方去点按钮！",
                )
                return ResponsePlan(handled=True)
            if bond is None:
                return ResponsePlan(handled=True)

            proposal_card = build_free_kinship_proposal_card(
                bond_id=bond.id,
                proposer_name=bond.user_a_name,
                target_name=bond.user_b_name,
                proposer_open_id=sender_open_id or None,
                target_open_id=target_open_id or None,
            )
            fallback = (
                f"自由结奶亲申请：{bond.user_a_name} 想与 {bond.user_b_name} 结为 1v1 自由奶亲！"
                "满 24 小时机器人私聊送奶蛋孵化奶家族新成员。"
            )
            sent = await _reply_card(
                context,
                runtime,
                proposal_card,
                fallback,
                card_banner_override=("milk-kinship", kinship_banner),
                collapsible=False,
            )
            if getattr(sent, "success", False) and getattr(sent, "message_id", None):
                await runtime.run_blocking(
                    runtime.store.set_free_kinship_card_message,
                    bond.id,
                    sent.message_id,
                )
            if sender_open_id:
                proposer_dm_card = build_free_kinship_proposer_dm_card(
                    bond_id=bond.id,
                    target_name=bond.user_b_name,
                )
                await _send_milk_egg_dm(
                    runtime,
                    sender_open_id,
                    proposer_dm_card,
                    f"💌 你向 {bond.user_b_name} 发出的 1v1 结奶亲申请已在群里贴出，静候佳音！",
                    banner_variant="milk-kinship",
                    banner=kinship_banner,
                )
            return ResponsePlan(handled=True)

        if sub_cmd == "dissolve":
            target_chat_id = None if context.chat_type == "p2p" else context.chat_id
            bond, status = await runtime.run_blocking(
                runtime.store.dissolve_free_kinship,
                user_id=context.sender_id,
                chat_id=target_chat_id,
            )
            if status != "dissolved" or bond is None:
                await _reply_text(
                    context,
                    runtime,
                    "你目前还是单身奶贵族，没有可解除的 1v1 自由奶亲哦～"
                    "去群里发「结奶亲 @某人」开启自由恋爱吧！",
                )
                return ResponsePlan(handled=True)
            sender_hash = runtime.store.identity_hash(context.sender_id)
            partner_name = bond.user_b_name if bond.user_a_hash == sender_hash else bond.user_a_name
            dissolve_card = build_free_kinship_dissolved_card(
                bond_id=bond.id,
                partner_name=partner_name,
                operator_name=sender_label,
            )
            await _reply_card(
                context,
                runtime,
                dissolve_card,
                f"{sender_label} 与 {partner_name} 已体面解除 1v1 自由奶亲。",
                card_banner_override=("milk-kinship", kinship_banner),
                collapsible=False,
            )
            return ResponsePlan(handled=True)

        # sub_cmd == "egg": 查奶蛋 / 孵奶蛋 —— 统一走私聊，绝不打扰群聊！
        now_dt = runtime.now()
        await runtime.run_blocking(runtime.store.spawn_due_milk_eggs, now=now_dt)
        filter_chat_id = None if context.chat_type == "p2p" else context.chat_id
        ready_eggs = await runtime.run_blocking(
            runtime.store.ready_milk_eggs_for_user,
            user_id=context.sender_id,
            chat_id=filter_chat_id,
        )
        if ready_eggs:
            egg = ready_eggs[0]
            egg_card = build_milk_egg_ready_card(
                egg_id=egg.id,
                parent_a_name=egg.parent_a_name,
                parent_b_name=egg.parent_b_name,
                egg_flavor=egg.egg_flavor,
            )
            fallback = (
                f"🥚 你们的 24 小时奶蛋成熟啦！{egg.parent_a_name} × {egg.parent_b_name}\n"
                f"蛋况：{egg.egg_flavor}"
            )
            if context.chat_type == "p2p":
                await _reply_card(
                    context,
                    runtime,
                    egg_card,
                    fallback,
                    card_banner_override=("milk-egg", egg_banner),
                    collapsible=False,
                )
            else:
                dm_res = await _send_milk_egg_dm(runtime, sender_open_id, egg_card, fallback)
                if getattr(dm_res, "success", False):
                    await _reply_text(
                        context,
                        runtime,
                        "🥚 你的 24 小时奶蛋已经悄悄发到咱俩私聊窗口啦，"
                        "快去私聊敲蛋，不打扰群友摸鱼～",
                    )
                else:
                    await _reply_text(
                        context,
                        runtime,
                        "🥚 你的奶蛋已经成熟！请直接点开机器人私聊发送「孵奶蛋」敲开，"
                        "避免刷屏打扰群聊～",
                    )
            return ResponsePlan(handled=True)

        bond = await runtime.run_blocking(
            runtime.store.active_free_kinship_for_user,
            user_id=context.sender_id,
            chat_id=filter_chat_id,
        )
        if bond is None:
            await _reply_text(
                context,
                runtime,
                "你还没有 1v1 自由奶亲哦～先在群里发送「@机器人 结奶亲 @某人」，"
                "双方同意后每满 24 小时机器人会私聊送神秘奶蛋！",
            )
            return ResponsePlan(handled=True)

        sender_hash = runtime.store.identity_hash(context.sender_id)
        partner_name = bond.user_b_name if bond.user_a_hash == sender_hash else bond.user_a_name
        remaining_text, remaining_mins = _format_egg_remaining(bond.next_egg_at, now_dt)
        hatched_rows = await runtime.run_blocking(
            runtime.store.hatched_eggs_for_bond,
            bond.id,
            limit=12,
        )
        hatched_names = [r.hatched_character for r in hatched_rows if r.hatched_character]
        waiting_card = build_milk_egg_waiting_card(
            bond_id=bond.id,
            partner_name=partner_name,
            remaining_text=remaining_text,
            remaining_minutes=remaining_mins,
            hatched_names=hatched_names,
        )
        fallback = (
            f"🥚 奶蛋保温箱：你与 {partner_name} 的下一颗奶蛋还差 {remaining_text}，"
            "满 24 小时机器人会自动私聊通知你敲蛋！"
        )
        if context.chat_type == "p2p":
            await _reply_card(
                context,
                runtime,
                waiting_card,
                fallback,
                card_banner_override=("milk-egg", egg_banner),
                collapsible=False,
            )
        else:
            dm_res = await _send_milk_egg_dm(runtime, sender_open_id, waiting_card, fallback)
            if getattr(dm_res, "success", False):
                await _reply_text(
                    context,
                    runtime,
                    f"🥚 奶蛋保温箱进度已悄悄发到你的私聊啦（还差 {remaining_text}），"
                    "群里继续安静摸鱼～",
                )
            else:
                await _reply_text(
                    context,
                    runtime,
                    f"🥚 你与 {partner_name} 的下一颗奶蛋还差 {remaining_text}，"
                    "满 24 小时我会私聊叫你来敲蛋～",
                )
        return ResponsePlan(handled=True)

    async def _handle_cancel_card(self, event: Any, runtime: BotRuntime) -> None:
        raw_bid = event.value.get("bond_id")
        if not isinstance(raw_bid, int):
            return
        kinship_banner = _kinship_banner(runtime)
        async with runtime.chat_lock(f"bond:{raw_bid}"):
            bond, status = await runtime.run_blocking(
                runtime.store.cancel_free_kinship,
                bond_id=raw_bid,
                proposer_id=event.operator_id,
            )
            if bond is None or status != "cancelled":
                return
            cancelled_card = build_free_kinship_cancelled_card(
                proposer_name=bond.user_a_name,
                target_name=bond.user_b_name,
            )
            wrapped_cancelled = _wrap_banner_card_for_update(
                runtime,
                cancelled_card,
                banner_variant="milk-kinship",
                banner=kinship_banner,
            )
            await runtime.update_card_message(event.message_id, wrapped_cancelled)
            if bond.card_message_id and bond.card_message_id != event.message_id:
                await runtime.update_card_message(bond.card_message_id, wrapped_cancelled)

    async def _handle_respond_card(self, event: Any, runtime: BotRuntime) -> None:
        raw_bid = event.value.get("bond_id")
        if isinstance(raw_bid, str) and raw_bid.isdigit():
            raw_bid = int(raw_bid)
        if not isinstance(raw_bid, int):
            return
        accept = event.value.get("action") == FREE_KINSHIP_ACCEPT_ACTION
        kinship_banner = _kinship_banner(runtime)
        async with runtime.chat_lock(event.chat_id or f"bond:{raw_bid}"):
            bond, status = await runtime.run_blocking(
                runtime.store.respond_free_kinship,
                bond_id=raw_bid,
                responder_id=event.operator_id,
                accept=accept,
                allow_any_responder=True,
            )
            if bond is None or status not in {"accepted", "rejected"}:
                return
            if status == "accepted":
                dialogue = pick_milk_kinship_dialogue(
                    bond.chat_id or event.chat_id,
                    bond.user_a_hash,
                    [bond.user_b_hash],
                )
                done_card = build_free_kinship_accepted_card(
                    bond_id=bond.id,
                    user_a_name=bond.user_a_name,
                    user_b_name=bond.user_b_name,
                    user_a_open_id=bond.user_a_open_id or None,
                    user_b_open_id=bond.user_b_open_id or None,
                    dialogue=dialogue,
                )
            else:
                done_card = build_free_kinship_rejected_card(
                    bond_id=bond.id,
                    user_a_name=bond.user_a_name,
                    user_b_name=bond.user_b_name,
                )
            wrapped_done = _wrap_banner_card_for_update(
                runtime,
                done_card,
                banner_variant="milk-kinship",
                banner=kinship_banner,
            )
            upd = await runtime.update_card_message(event.message_id, wrapped_done)
            if not getattr(upd, "success", True):
                LOGGER.error(
                    "Failed to update free kinship card bond_id=%s error=%s",
                    bond.id,
                    getattr(upd, "error", None),
                )
            if bond.card_message_id and bond.card_message_id != event.message_id:
                await runtime.update_card_message(bond.card_message_id, wrapped_done)
            if bond.user_a_open_id:
                proposer_result_card = build_free_kinship_proposer_result_dm_card(
                    bond_id=bond.id,
                    target_name=bond.user_b_name,
                    accepted=(status == "accepted"),
                )
                await _send_milk_egg_dm(
                    runtime,
                    bond.user_a_open_id,
                    proposer_result_card,
                    (
                        f"🎉 {bond.user_b_name} 答应和你结为 1v1 自由奶亲啦！"
                        "24 小时后私聊送第一颗神秘奶蛋～"
                        if status == "accepted"
                        else f"🍗 {bond.user_b_name} 婉拒了这次求亲，奶龙给你塞了根安慰鸡腿～"
                    ),
                    banner_variant="milk-kinship",
                    banner=kinship_banner,
                )

    async def _handle_hatch_egg_card(self, event: Any, runtime: BotRuntime) -> None:
        raw_eid = event.value.get("egg_id")
        if isinstance(raw_eid, str) and raw_eid.isdigit():
            raw_eid = int(raw_eid)
        if not isinstance(raw_eid, int):
            return
        egg_banner = _egg_banner(runtime)
        async with runtime.chat_lock(f"egg:{raw_eid}"):
            hatch_result, status = await runtime.run_blocking(
                runtime.store.hatch_milk_egg,
                egg_id=raw_eid,
                hatcher_id=event.operator_id,
            )
            if hatch_result is None or status != "hatched":
                return
            egg = hatch_result.egg
            character = hatch_result.character
            _, rarity_label = family_character_rarity(character)
            series = family_character_series(character)
            blurb = describe_family_character(character)
            portrait_key = await _upload_character_portrait_key(runtime, character)
            operator_hash = runtime.store.identity_hash(event.operator_id)
            hatcher_name = (
                egg.parent_a_name if operator_hash == egg.parent_a_hash else egg.parent_b_name
            )
            partner_open_id = (
                egg.parent_b_open_id if operator_hash == egg.parent_a_hash else egg.parent_a_open_id
            )

            def _fmt_unlock(name: str, rec: Any) -> str:
                tag = (
                    "🆕 全群首发！"
                    if rec.is_group_first
                    else ("✨ 首次解锁！" if rec.is_first_time else f"已有 ×{rec.draw_count}")
                )
                return f"- **{name}**：{tag}（图鉴 {rec.unlocked_total}/{rec.total_characters}）"

            unlock_summary = "\n".join([
                _fmt_unlock(egg.parent_a_name, hatch_result.parent_a_unlock),
                _fmt_unlock(egg.parent_b_name, hatch_result.parent_b_unlock),
            ])
            hatched_card = build_milk_egg_hatched_card(
                egg_id=egg.id,
                character=character,
                series=series,
                rarity_label=rarity_label,
                blurb=blurb,
                parent_a_name=egg.parent_a_name,
                parent_b_name=egg.parent_b_name,
                hatcher_name=hatcher_name,
                unlock_summary=unlock_summary,
                portrait_image_key=portrait_key,
            )
            wrapped_hatched = _wrap_banner_card_for_update(
                runtime,
                hatched_card,
                banner_variant="milk-egg",
                banner=egg_banner,
            )
            await runtime.update_card_message(event.message_id, wrapped_hatched)
            if partner_open_id:
                await _send_milk_egg_dm(
                    runtime,
                    partner_open_id,
                    hatched_card,
                    f"🎉 你的奶亲 {hatcher_name} 敲开了奶蛋，"
                    f"孵出了【{character}】（{rarity_label}），你已同步解锁图鉴！",
                )


# ---- Mod 3: FamilyAlbumMod ----
class FamilyAlbumMod(BaseBotMod):
    """奶家族图鉴收集册、本群图鉴榜与重复款转赠 Mod。"""

    spec = ModSpec(
        mod_id="milk_family_album",
        name="奶家族图鉴",
        category="游戏",
        priority=9_972,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶家族图鉴 / 图鉴榜 / 送盲盒 @群友 角色名",
                description=(
                    "查看个人 108 位奶家族图鉴收集墙与进度，查看本群图鉴排行，"
                    "或把多余的重复款转赠给群友。"
                ),
                examples=("奶家族图鉴", "图鉴榜", "送盲盒 @群友 奶水豚"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "奶家族图鉴", "我的奶家族", "盲盒图鉴", "图鉴收集册",
                "图鉴榜", "收集榜", "送盲盒",
            ),
            description="查看个人奶家族图鉴收集墙、本群图鉴榜或向群友转赠重复盲盒角色",
            example="奶家族图鉴",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        return bool(addressed and parse_milk_family_album_command(context.text) is not None)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        parsed_album = parse_milk_family_album_command(context.text)
        if parsed_album is None:
            return ResponsePlan()
        action, arg = parsed_album
        mentioned_users = _mentioned_users_from_context(context, runtime)

        if action == "board":
            board = await runtime.run_blocking(
                runtime.store.milk_family_album_leaderboard,
                chat_id=context.chat_id,
            )
            if not board:
                await _reply_text(
                    context,
                    runtime,
                    "本群还没有人解锁奶家族图鉴，先发「奶家族盲盒」或「猜剪影」开第一只吧！",
                )
                return ResponsePlan(handled=True)
            total = len(FAMILY_CHARACTERS)
            lines = [
                f"{idx}. {name} · 已解锁 {uniq}/{total} 位（累计 {cnt} 抽）"
                for idx, (name, uniq, cnt) in enumerate(board, start=1)
            ]
            caption = "本群奶家族图鉴榜\n" + "\n".join(lines)
            card = {
                "schema": "2.0",
                "config": {"summary": {"content": "本群奶家族图鉴收集排行"}},
                "header": {
                    "template": "yellow",
                    "title": {"tag": "plain_text", "content": "奶家族图鉴榜"},
                },
                "body": {"elements": [
                    {"tag": "markdown", "content": "\n".join(lines)},
                    {
                        "tag": "markdown",
                        "content": (
                            "发「奶家族盲盒」或「猜剪影」均可解锁图鉴，"
                            "重复款可用「送盲盒 @群友 角色名」转赠。"
                        ),
                    },
                ]},
            }
            await _reply_card(context, runtime, card, caption)
            return ResponsePlan(handled=True)

        if action == "gift":
            if not mentioned_users:
                await _reply_text(
                    context,
                    runtime,
                    "请 @ 一位群友并附上要赠送的角色名，例如：送盲盒 @群友 奶水豚",
                )
                return ResponsePlan(handled=True)
            target_id, target_raw_name = mentioned_users[0]
            cleaned_arg = _strip_mention_tokens(arg, context)
            if target_raw_name:
                cleaned_arg = (
                    cleaned_arg.replace(f"@{target_raw_name}", "")
                    .replace(target_raw_name, "")
                    .strip()
                )
            character = match_family_character_guess(cleaned_arg)
            if not character:
                await _reply_text(
                    context,
                    runtime,
                    "没认出要送的奶家族角色名，例如：送盲盒 @群友 奶水豚",
                )
                return ResponsePlan(handled=True)
            sender_label, _ = await runtime.resolve_user_label(
                context.sender_id,
                context.sender_name,
            )
            receiver_label, _ = await runtime.resolve_user_label(target_id, target_raw_name)
            ok, reason, unlock = await runtime.run_blocking(
                runtime.store.gift_milk_family_character,
                chat_id=context.chat_id,
                sender_id=context.sender_id,
                receiver_id=target_id,
                receiver_name=receiver_label,
                character=character,
            )
            if not ok or unlock is None:
                await _reply_text(context, runtime, reason)
                return ResponsePlan(handled=True)
            status_text = (
                f"✨ {receiver_label} 首次解锁该角色！"
                f"（图鉴进度 {unlock.unlocked_total}/{unlock.total_characters}）"
                if unlock.is_first_time
                else f"{receiver_label} 现持有 {unlock.draw_count} 只"
                f"（图鉴进度 {unlock.unlocked_total}/{unlock.total_characters}）"
            )
            await _reply_text(
                context,
                runtime,
                f"🎁 {sender_label} 把多余的【{character}】送给了 {receiver_label}！\n"
                f"{status_text}",
            )
            return ResponsePlan(handled=True)

        owner_label, _ = await runtime.resolve_user_label(context.sender_id, context.sender_name)
        unlocked = await runtime.run_blocking(
            runtime.store.milk_family_album,
            chat_id=context.chat_id,
            user_id=context.sender_id,
        )
        total = len(FAMILY_CHARACTERS)
        unlocked_count = sum(1 for c in FAMILY_CHARACTERS if unlocked.get(c, 0) > 0)
        series_lines = [
            f"· {series}：{sum(1 for c in members if unlocked.get(c, 0) > 0)}/{len(members)}"
            for series, members in FAMILY_SERIES_MAP.items()
        ]
        wall_png = await runtime.run_blocking(
            render_family_album_wall,
            unlocked,
            owner_name=owner_label,
            asset_dir=_milk_family_dir(runtime),
        )
        caption = (
            f"{owner_label} 的奶家族图鉴（{unlocked_count}/{total}）\n"
            + "\n".join(series_lines)
            + "\n发「奶家族盲盒」或「猜剪影」继续解锁！"
        )
        if runtime.platform == "feishu":
            img_key = await runtime.upload_feishu_card_image(wall_png)
            elements: list[dict[str, Any]] = []
            if img_key:
                elements.append({
                    "tag": "img",
                    "img_key": img_key,
                    "scale_type": "fit_horizontal",
                    "preview": True,
                    "alt": {"tag": "plain_text", "content": f"{owner_label} 的奶家族图鉴"},
                })
            elements.extend([
                {
                    "tag": "markdown",
                    "content": (
                        f"已解锁 **{unlocked_count} / {total}** 位"
                        "（点击图片可放大查看全墙）"
                    ),
                },
                {"tag": "markdown", "content": "\n".join(series_lines)},
                {
                    "tag": "markdown",
                    "content": "发「图鉴榜」看本群进度排行 · 重复款可发「送盲盒 @群友 角色名」送人",
                },
            ])
            card = {
                "schema": "2.0",
                "config": {
                    "summary": {"content": f"{owner_label} 的奶家族图鉴：{unlocked_count}/{total}"}
                },
                "header": {
                    "template": "yellow",
                    "title": {"tag": "plain_text", "content": "奶家族图鉴收集册"},
                },
                "body": {"elements": elements},
            }
            await _reply_card(context, runtime, card, caption)
        else:
            await _reply_image(context, runtime, wall_png, caption)
        return ResponsePlan(handled=True)


# ---- Mod 4: FamilyBlindBoxMod ----
class FamilyBlindBoxMod(BaseBotMod):
    """每日一次奶家族盲盒开箱 Mod。"""

    spec = ModSpec(
        mod_id="milk_family_blind_box",
        name="奶家族盲盒",
        category="游戏",
        priority=9_970,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶家族盲盒 / 奶家族 / 家族盲盒",
                description="每人每天免费开一次奶家族盲盒，随机抽一位角色并记录是否首次解锁或全群首发。",
                examples=("奶家族盲盒", "家族盲盒"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶家族盲盒", "奶家族", "家族盲盒", "开盲盒", "抽盲盒"),
            description="随机抽一位奶家族角色并记录今日盲盒解锁结果",
            example="奶家族盲盒",
        ),
    )

    def __init__(self) -> None:
        self._recent_draws_by_chat: dict[str, deque[str]] = {}

    def _recent_draws(self, runtime: BotRuntime, chat_id: str) -> deque[str]:
        helper = runtime.helper("recent_blind_box_draws")
        if callable(helper):
            return helper(chat_id)
        return self._recent_draws_by_chat.setdefault(chat_id, deque(maxlen=12))

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        return bool(addressed and context.text.strip() in {"奶家族盲盒", "奶家族", "家族盲盒"})

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        recent_draws = self._recent_draws(runtime, context.chat_id)
        fresh_characters = [c for c in FAMILY_CHARACTERS if c not in recent_draws]
        candidate = secrets.choice(fresh_characters or FAMILY_CHARACTERS)
        owner_label, _ = await runtime.resolve_user_label(context.sender_id, context.sender_name)
        today_str = runtime.now().date().isoformat()
        unlock = await runtime.run_blocking(
            runtime.store.draw_daily_milk_family_blind_box,
            chat_id=context.chat_id,
            user_id=context.sender_id,
            character=candidate,
            day=today_str,
            display_name=owner_label,
        )
        character = unlock.character
        if not unlock.already_drawn_today:
            recent_draws.append(character)
        blurb = describe_family_character(character)
        _, rarity_label = family_character_rarity(character)
        series = family_character_series(character)
        total_members = len(FAMILY_CHARACTERS)

        if unlock.already_drawn_today:
            caption = (
                "今天已经开过奶家族盲盒啦（每人每天限抽 1 次）！\n"
                f"你今天抽到的是：【{character}】"
                f"（{series} · {rarity_label} · 图鉴 {unlock.unlocked_total}/{total_members}）\n"
                "明天 0 点再来开新盲盒吧～现在可以发「奶家族图鉴」看收集墙，"
                "或发「猜剪影」答对继续解锁！"
            )
            card = {
                "schema": "2.0",
                "config": {
                    "summary": {
                        "content": f"今日奶家族盲盒已开箱：{character}（明天 0 点再来）"
                    }
                },
                "header": {
                    "template": "yellow",
                    "title": {"tag": "plain_text", "content": "今日盲盒已开箱"},
                },
                "body": {"elements": [
                    {
                        "tag": "markdown",
                        "content": (
                            f"今天已经开过盲盒啦！你今天抽到的是：**{character}**"
                            f"（{series} · {rarity_label}）"
                        ),
                    },
                    {
                        "tag": "markdown",
                        "content": (
                            f"当前图鉴进度：**{unlock.unlocked_total} / {total_members}**"
                            f"（现持有 {unlock.draw_count} 只）"
                        ),
                    },
                    {
                        "tag": "markdown",
                        "content": (
                            "每人每天限抽 1 次，明天 0 点刷新 · "
                            "发「奶家族图鉴」看收集墙，或发「猜剪影」继续解锁！"
                        ),
                    },
                ]},
            }
            await _reply_card(context, runtime, card, caption)
            return ResponsePlan(handled=True)

        if unlock.is_group_first:
            unlock_badge = (
                f"🏆 全群首发！✨ 你是第一次抽到它！"
                f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
            )
        elif unlock.is_first_time:
            unlock_badge = (
                f"✨ 首次解锁新成员！"
                f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
            )
        else:
            unlock_badge = (
                f"♻️ 重复款（已抽到第 {unlock.draw_count} 次 · "
                f"图鉴 {unlock.unlocked_total}/{total_members}，"
                f"可发「送盲盒 @群友 {character}」转赠）"
            )
        caption = (
            f"奶家族盲盒开箱！\n"
            f"你抽到了：{character}（{series} · {rarity_label}）\n"
            f"{unlock_badge}\n"
            f"{blurb}"
        )
        first_tag = "✨首次抽中" if unlock.is_first_time else "重复款"
        card = {
            "schema": "2.0",
            "config": {
                "summary": {
                    "content": (
                        f"奶家族盲盒：{first_tag} {character}"
                        f"（{unlock.unlocked_total}/{total_members}）"
                    )
                }
            },
            "header": {
                "template": "yellow",
                "title": {"tag": "plain_text", "content": "奶家族盲盒"},
            },
            "body": {"elements": [
                {
                    "tag": "markdown",
                    "content": f"你抽到了：**{character}**（{series} · {rarity_label}）",
                    "text_size": "heading",
                },
                {"tag": "markdown", "content": unlock_badge},
                {"tag": "markdown", "content": blurb},
                {
                    "tag": "markdown",
                    "content": (
                        "每人每天限抽 1 次 · 发「奶家族图鉴」查看 108 格收集墙，"
                        "或发「结奶亲 @群友」24h 私聊孵蛋"
                    ),
                },
            ]},
        }
        image = _milk_family_dir(runtime) / f"{character}.png"
        if runtime.platform == "feishu" and image.is_file():
            image_key = await runtime.upload_feishu_card_image(image.read_bytes())
            if image_key:
                card["body"]["elements"].insert(
                    0,
                    _theme_image(image_key, alt=f"奶家族角色：{character}"),
                )
        await _reply_card(context, runtime, card, caption)
        return ResponsePlan(handled=True)


# ---- Mod 5: SilhouetteGuessMod ----
class SilhouetteGuessMod(BaseBotMod):
    """奶家族剪影猜猜看 Mod（文字指令 + 飞书卡片内置输入框提交 + 公布答案回调）。"""

    spec = ModSpec(
        mod_id="silhouette_guess",
        name="奶家族剪影猜猜看",
        category="游戏",
        priority=9_968,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="猜剪影 / 剪影榜 / 公布剪影答案",
                description=(
                    "开启一局奶家族剪影猜猜看，看轮廓线索抢答角色名，"
                    "答对 +1 分并自动解锁图鉴。"
                ),
                examples=("猜剪影", "剪影榜", "公布剪影答案"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "猜剪影", "剪影猜猜看", "剪影猜奶家族", "剪影猜角色",
                "来局剪影", "剪影榜", "公布剪影答案",
            ),
            description="开启奶家族剪影猜猜看、查看剪影榜或公布当前剪影题答案",
            example="猜剪影",
        ),
    )

    def __init__(self, *, store: Any = None) -> None:
        self._store = store
        self._open_silhouette_chats: set[str] = set()
        self._silhouette_lock = asyncio.Lock()
        self._silhouette_chat_locks: dict[str, asyncio.Lock] = {}
        self._silhouette_last_start_at: dict[str, float] = {}
        self._recent_draws_by_chat: dict[str, deque[str]] = {}

    def bind_store(self, store: Any) -> None:
        self._store = store

    @property
    def card_actions(self) -> Mapping[str, CardActionHandler]:
        return {
            SILHOUETTE_GUESS_FIELD: self.handle_submit_card,
            SILHOUETTE_REVEAL_ACTION: self.handle_reveal_card,
            SILHOUETTE_NEXT_ACTION: self._handle_next_card,
        }

    def _recent_draws(self, runtime: BotRuntime, chat_id: str) -> deque[str]:
        helper = runtime.helper("recent_blind_box_draws")
        if callable(helper):
            return helper(chat_id)
        return self._recent_draws_by_chat.setdefault(chat_id, deque(maxlen=12))

    async def _sync_open_silhouette_chat(self, runtime: BotRuntime, chat_id: str) -> None:
        still_open = await runtime.run_blocking(
            runtime.store.has_open_silhouette_round,
            chat_id=chat_id,
        )
        if still_open:
            self._open_silhouette_chats.add(chat_id)
        else:
            self._open_silhouette_chats.discard(chat_id)

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        if parse_silhouette_command(context.text) is not None:
            return addressed
        # 飞书统一通过剪影卡片内置输入框作答，避免拦截群里日常聊天（如「奶粉」「奶茶」等）。
        if context.platform == "feishu":
            return False
        if match_family_character_guess(context.text) is not None:
            if context.chat_id in self._open_silhouette_chats:
                return True
            if context.reply_to_message_id and self._store is not None:
                return (
                    self._store.silhouette_round_by_card(
                        card_message_id=context.reply_to_message_id,
                    )
                    is not None
                )
        return False

    async def send_puzzle(
        self,
        runtime: BotRuntime,
        chat_id: str,
        *,
        initiator_id: str | None = None,
        initiator_name: str | None = None,
        reply_to: str | None = None,
    ) -> None:
        if self._store is None:
            self._store = runtime.store
        chat_lock = self._silhouette_chat_locks.setdefault(chat_id, asyncio.Lock())
        async with chat_lock:
            now_mono = time_module.monotonic()
            if now_mono - self._silhouette_last_start_at.get(chat_id, 0.0) < 5.0:
                if reply_to:
                    await runtime.send_message(
                        chat_id,
                        {"text": "剪影题刚发出来，别急着连开哦，等 5 秒再试～"},
                        {"reply_to": reply_to},
                    )
                return
            recent_draws = self._recent_draws(runtime, chat_id)
            pool = [c for c in FAMILY_CHARACTERS if c not in recent_draws]
            chosen = secrets.choice(pool or FAMILY_CHARACTERS)
            round_, existing = await runtime.run_blocking(
                runtime.store.try_start_silhouette_round,
                chat_id=chat_id,
                character=chosen,
                stale_minutes=10,
            )
            if round_ is None and existing is not None:
                self._open_silhouette_chats.add(chat_id)
                if reply_to:
                    await runtime.send_message(
                        chat_id,
                        {
                            "text": (
                                f"本群第 #{existing.id} 题还在进行中哦！"
                                "请先在上方剪影卡片的输入框里作答，或点「公布本题答案」结束当前题～"
                            )
                        },
                        {"reply_to": reply_to},
                    )
                return
            assert round_ is not None
            recent_draws.append(round_.character)
            self._silhouette_last_start_at[chat_id] = now_mono
            self._open_silhouette_chats.add(chat_id)

            initiator_label = ""
            initiator_open_id: str | None = None
            if initiator_id:
                initiator_label, _ = await runtime.resolve_user_label(initiator_id, initiator_name)
                if runtime.platform == "feishu":
                    initiator_open_id = _raw_user_open_id(runtime, initiator_id)

            series = family_character_series(round_.character)
            _, rarity_label = family_character_rarity(round_.character)
            img_path = _milk_family_dir(runtime) / f"{round_.character}.png"
            puzzle_png = await runtime.run_blocking(
                render_silhouette_puzzle,
                img_path,
                hint_series=series,
                hint_rarity=rarity_label,
                round_no=round_.id,
            )
            prompt = (
                f"奶家族剪影猜猜看 #{round_.id} 开始！（共 {len(FAMILY_CHARACTERS)} 位成员）\n"
                f"线索：{series} · {rarity_label}\n"
                "请在卡片输入框输入角色名抢答，答对 +1 分并自动解锁该角色图鉴！"
            )
            if runtime.platform == "feishu":
                puzzle_key = await runtime.upload_feishu_card_image(puzzle_png)
                card = build_silhouette_card(
                    round_id=round_.id,
                    series=series,
                    rarity_label=rarity_label,
                    image_key=puzzle_key,
                    state="open",
                    initiator_label=initiator_label,
                    initiator_open_id=initiator_open_id,
                )
                options = {"reply_to": reply_to} if reply_to else None
                sent = await runtime.send_message(
                    chat_id,
                    {"card": card, "fallback_text": prompt},
                    options,
                )
                if getattr(sent, "success", False) and getattr(sent, "message_id", None):
                    await runtime.run_blocking(
                        runtime.store.bind_silhouette_card,
                        round_id=round_.id,
                        card_message_id=sent.message_id,
                        puzzle_image_key=puzzle_key or "",
                    )
                else:
                    await runtime.run_blocking(
                        runtime.store.close_silhouette_round,
                        round_id=round_.id,
                    )
                    await self._sync_open_silhouette_chat(runtime, chat_id)
                    LOGGER.error(
                        "Failed to send silhouette puzzle card: %s",
                        getattr(sent, "error", None),
                    )
                return

            options = {"reply_to": reply_to} if reply_to else None
            sent = await runtime.send_message(
                chat_id,
                {"image": {"source": puzzle_png}, "caption": prompt},
                options,
            )
            if getattr(sent, "success", False) and getattr(sent, "message_id", None):
                await runtime.run_blocking(
                    runtime.store.bind_silhouette_card,
                    round_id=round_.id,
                    card_message_id=sent.message_id,
                )

    async def _update_card_after_settle(
        self,
        runtime: BotRuntime,
        *,
        result: Any,
        winner_label: str,
        winner_id: str,
        unlock_note: str,
    ) -> None:
        if runtime.platform != "feishu" or not result.card_message_id:
            return
        series = family_character_series(result.character)
        _, rarity_label = family_character_rarity(result.character)
        if result.first_correct:
            img_path = _milk_family_dir(runtime) / f"{result.character}.png"
            reveal_key = (
                await runtime.upload_feishu_card_image(img_path.read_bytes())
                if img_path.is_file()
                else result.puzzle_image_key
            )
            card = build_silhouette_card(
                round_id=result.round_id,
                series=series,
                rarity_label=rarity_label,
                image_key=reveal_key or result.puzzle_image_key,
                state="solved",
                character=result.character,
                bio=describe_family_character(result.character),
                attempts=result.attempts,
                winner_label=winner_label,
                winner_open_id=_raw_user_open_id(runtime, winner_id) if winner_id else None,
                score=result.score,
                unlock_note=unlock_note,
            )
            upd = await runtime.update_card_message(result.card_message_id, card)
            if not getattr(upd, "success", True):
                LOGGER.warning(
                    "Failed to update solved silhouette card: %s",
                    getattr(upd, "error", None),
                )
        elif not result.already_settled:
            card = build_silhouette_card(
                round_id=result.round_id,
                series=series,
                rarity_label=rarity_label,
                image_key=result.puzzle_image_key or None,
                state="open",
                attempts=result.attempts,
            )
            upd = await runtime.update_card_message(result.card_message_id, card)
            if not getattr(upd, "success", True):
                LOGGER.warning(
                    "Failed to update open silhouette card: %s",
                    getattr(upd, "error", None),
                )

    async def handle_submit_card(self, event: Any, runtime: BotRuntime) -> None:
        if self._store is None:
            self._store = runtime.store
        form_value = getattr(event, "form_value", {}) or {}
        raw_guess = form_value.get(SILHOUETTE_GUESS_FIELD)
        if not isinstance(raw_guess, str) or not event.chat_id or not event.operator_id:
            return
        raw_guess = raw_guess.strip()
        if not raw_guess:
            return
        operator_label, _ = await runtime.resolve_user_label(event.operator_id, None)
        guess_char = match_family_character_guess(raw_guess, allow_short=True)
        chat_lock = self._silhouette_chat_locks.setdefault(event.chat_id, asyncio.Lock())
        async with chat_lock:
            bound = await runtime.run_blocking(
                runtime.store.silhouette_round_by_card,
                card_message_id=event.message_id,
            )
            # 题目已结束或网关重放历史回调时直接静默返回，绝不再向群里刷屏。
            if bound is None or bound.status != "open":
                return
            if guess_char is None:
                entry = f"{operator_label} 猜「{raw_guess[:16]}」— 奶家族里没找到这位哦"
                if entry in bound.attempts:
                    return
                attempts = await runtime.run_blocking(
                    runtime.store.record_silhouette_attempt,
                    round_id=bound.id,
                    entry=entry,
                )
                series = family_character_series(bound.character)
                _, rarity_label = family_character_rarity(bound.character)
                card = build_silhouette_card(
                    round_id=bound.id,
                    series=series,
                    rarity_label=rarity_label,
                    image_key=bound.puzzle_image_key or None,
                    state="open",
                    attempts=attempts,
                )
                upd = await runtime.update_card_message(event.message_id, card)
                if not getattr(upd, "success", True):
                    LOGGER.warning(
                        "Failed to update silhouette card on invalid guess: %s",
                        getattr(upd, "error", None),
                    )
                return
            wrong_entry = f"{operator_label} 猜「{raw_guess}」— 不对哦"
            if guess_char != bound.character and wrong_entry in bound.attempts:
                return
            result = await runtime.run_blocking(
                runtime.store.settle_silhouette_round,
                chat_id=event.chat_id,
                guess=guess_char,
                sender_id=event.operator_id,
                display_name=operator_label,
                card_message_id=event.message_id,
                raw_guess=raw_guess,
            )
            await self._sync_open_silhouette_chat(runtime, event.chat_id)
            if result is None or result.already_settled:
                return
            unlock_note = _format_silhouette_unlock_note(result.character, result.unlock)
            await self._update_card_after_settle(
                runtime,
                result=result,
                winner_label=operator_label,
                winner_id=event.operator_id,
                unlock_note=unlock_note,
            )
            if result.first_correct:
                LOGGER.info(
                    "Silhouette settled via card round_id=%d character=%s score=%d",
                    result.round_id,
                    result.character,
                    result.score,
                )
                note_suffix = f"\n{unlock_note}" if unlock_note else ""
                await runtime.send_message(
                    event.chat_id,
                    {
                        "text": (
                            f"🎉 {operator_label} 抢答对了第 #{result.round_id} 题！"
                            f"剪影正是【{result.character}】！\n"
                            f"剪影榜积分 +1（当前 {result.score} 分）{note_suffix}"
                        )
                    },
                    {"reply_to": event.message_id},
                )

    async def handle_reveal_card(self, event: Any, runtime: BotRuntime) -> None:
        if self._store is None:
            self._store = runtime.store
        if not event.chat_id:
            return
        raw_rid = event.value.get("round_id") if isinstance(event.value, Mapping) else None
        round_id = int(raw_rid) if isinstance(raw_rid, int) else None
        operator_label = (
            (await runtime.resolve_user_label(event.operator_id, None))[0]
            if event.operator_id
            else "群友"
        )
        chat_lock = self._silhouette_chat_locks.setdefault(event.chat_id, asyncio.Lock())
        async with chat_lock:
            target = (
                await runtime.run_blocking(runtime.store.silhouette_round_by_id, round_id=round_id)
                if round_id is not None
                else await runtime.run_blocking(
                    runtime.store.silhouette_round_by_card,
                    card_message_id=event.message_id,
                )
            )
            if target is None or target.status != "open":
                return
            await runtime.run_blocking(runtime.store.close_silhouette_round, round_id=target.id)
            await self._sync_open_silhouette_chat(runtime, event.chat_id)
            series = family_character_series(target.character)
            _, rarity_label = family_character_rarity(target.character)
            img_path = _milk_family_dir(runtime) / f"{target.character}.png"
            reveal_key = (
                await runtime.upload_feishu_card_image(img_path.read_bytes())
                if img_path.is_file()
                else target.puzzle_image_key
            )
            card = build_silhouette_card(
                round_id=target.id,
                series=series,
                rarity_label=rarity_label,
                image_key=reveal_key or target.puzzle_image_key,
                state="revealed",
                character=target.character,
                bio=describe_family_character(target.character),
                attempts=target.attempts,
                revealer_label=operator_label,
                revealer_open_id=_raw_user_open_id(runtime, event.operator_id)
                if event.operator_id
                else None,
            )
            upd = await runtime.update_card_message(event.message_id, card)
            if not getattr(upd, "success", True):
                LOGGER.warning(
                    "Failed to update revealed silhouette card: %s",
                    getattr(upd, "error", None),
                )

    async def _handle_next_card(self, event: Any, runtime: BotRuntime) -> None:
        # 禁用旧卡片按钮自动弹新题，避免历史卡片被误点或网关重放导致群里凭空弹题。
        _ = (event, runtime)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        if self._store is None:
            self._store = runtime.store
        sil_cmd = parse_silhouette_command(context.text)
        if sil_cmd == "board":
            board = await runtime.run_blocking(
                runtime.store.silhouette_ranking,
                chat_id=context.chat_id,
            )
            if not board:
                await _reply_text(
                    context,
                    runtime,
                    "本群还没有剪影猜猜看积分记录，发「猜剪影」开第一局吧！",
                )
                return ResponsePlan(handled=True)
            lines = [f"{i}. {name} · {score} 分" for i, (name, score) in enumerate(board, start=1)]
            await _reply_text(context, runtime, "本群奶家族剪影猜猜看榜\n" + "\n".join(lines))
            return ResponsePlan(handled=True)

        if sil_cmd == "reveal":
            revealer_label, _ = await runtime.resolve_user_label(
                context.sender_id,
                context.sender_name,
            )
            async with self._silhouette_lock:
                round_ = (
                    await runtime.run_blocking(
                        runtime.store.silhouette_round_by_card,
                        card_message_id=context.reply_to_message_id,
                    )
                    if context.reply_to_message_id
                    else None
                )
                if round_ is None or round_.status != "open":
                    round_ = await runtime.run_blocking(
                        runtime.store.open_silhouette_round,
                        chat_id=context.chat_id,
                    )
                if round_ is not None:
                    await runtime.run_blocking(
                        runtime.store.close_silhouette_round,
                        round_id=round_.id,
                    )
                await self._sync_open_silhouette_chat(runtime, context.chat_id)
            if round_ is None:
                await _reply_text(
                    context,
                    runtime,
                    "当前没有进行中的剪影猜猜看，发「猜剪影」开一局吧！",
                )
                return ResponsePlan(handled=True)
            img_path = _milk_family_dir(runtime) / f"{round_.character}.png"
            series = family_character_series(round_.character)
            _, rarity_label = family_character_rarity(round_.character)
            if runtime.platform == "feishu" and round_.card_message_id:
                reveal_key = (
                    await runtime.upload_feishu_card_image(img_path.read_bytes())
                    if img_path.is_file()
                    else round_.puzzle_image_key
                )
                card = build_silhouette_card(
                    round_id=round_.id,
                    series=series,
                    rarity_label=rarity_label,
                    image_key=reveal_key or round_.puzzle_image_key,
                    state="revealed",
                    character=round_.character,
                    bio=describe_family_character(round_.character),
                    attempts=round_.attempts,
                    revealer_label=revealer_label,
                    revealer_open_id=_raw_user_open_id(runtime, context.sender_id),
                )
                upd = await runtime.update_card_message(round_.card_message_id, card)
                if not getattr(upd, "success", True):
                    LOGGER.warning(
                        "Failed to update silhouette card on text reveal: %s",
                        getattr(upd, "error", None),
                    )
            reveal_text = (
                f"第 #{round_.id} 题剪影答案揭晓：是【{round_.character}】！\n"
                f"{describe_family_character(round_.character)}\n"
                "本局无人得分，发「猜剪影」开启下一题。"
            )
            if runtime.platform != "feishu" and img_path.is_file():
                await _reply_image(
                    context,
                    runtime,
                    img_path,
                    reveal_text,
                    as_card_on_feishu=True,
                    alt=f"剪影答案：{round_.character}",
                )
            else:
                await _reply_text(context, runtime, reveal_text)
            return ResponsePlan(handled=True)

        if sil_cmd == "start":
            await self.send_puzzle(
                runtime,
                context.chat_id,
                initiator_id=context.sender_id,
                initiator_name=context.sender_name,
                reply_to=context.message_id,
            )
            return ResponsePlan(handled=True)

        if runtime.platform == "feishu":
            return ResponsePlan()

        guess_char = match_family_character_guess(context.text)
        if guess_char is None:
            return ResponsePlan()

        winner_label, _ = await runtime.resolve_user_label(context.sender_id, context.sender_name)
        target_card_id = context.reply_to_message_id or None
        async with self._silhouette_lock:
            if target_card_id:
                bound = await runtime.run_blocking(
                    runtime.store.silhouette_round_by_card,
                    card_message_id=target_card_id,
                )
                if bound is None:
                    target_card_id = None
            result = await runtime.run_blocking(
                runtime.store.settle_silhouette_round,
                chat_id=context.chat_id,
                guess=guess_char,
                sender_id=context.sender_id,
                display_name=winner_label,
                card_message_id=target_card_id,
                raw_guess=context.text.strip(),
            )
            await self._sync_open_silhouette_chat(runtime, context.chat_id)
        if result is None:
            return ResponsePlan()
        unlock_note = _format_silhouette_unlock_note(result.character, result.unlock)
        await self._update_card_after_settle(
            runtime,
            result=result,
            winner_label=winner_label,
            winner_id=context.sender_id,
            unlock_note=unlock_note,
        )
        if result.first_correct:
            note_suffix = f"\n{unlock_note}" if unlock_note else ""
            win_text = (
                f"🎉 {winner_label} 抢答对了第 #{result.round_id} 题！"
                f"剪影正是【{result.character}】！\n"
                f"剪影榜积分 +1（当前 {result.score} 分）{note_suffix}\n"
                f"{describe_family_character(result.character)}"
            )
            img_path = _milk_family_dir(runtime) / f"{result.character}.png"
            if runtime.platform != "feishu" and img_path.is_file():
                await _reply_image(
                    context,
                    runtime,
                    img_path,
                    win_text,
                    as_card_on_feishu=True,
                    alt=f"剪影正解：{result.character}",
                )
            else:
                await _reply_text(context, runtime, win_text)
        elif result.already_settled:
            winner_str = f" {result.winner_name} " if result.winner_name else "别人"
            await _reply_text(
                context,
                runtime,
                f"慢了一步！第 #{result.round_id} 题已经被{winner_str}抢先答对啦"
                f"（答案：【{result.character}】）！",
            )
        elif not result.correct:
            await _reply_text(
                context,
                runtime,
                f"第 #{result.round_id} 题不是「{guess_char}」哦，再仔细看看剪影轮廓！",
            )
        return ResponsePlan(handled=True)


# ---- Mod 6: MilkBrawlMod ----
class MilkBrawlMod(BaseBotMod):
    """奶家族 3 回合抢鸡腿大乱斗与鸡腿富豪榜 Mod。"""

    spec = ModSpec(
        mod_id="milk_brawl",
        name="奶家族大乱斗",
        category="游戏",
        priority=9_966,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="大乱斗 @群友 [角色名] / 抢鸡腿 @群友 / 鸡腿榜",
                description=(
                    "派出奶家族角色进行 3 回合抢鸡腿大乱斗（含反转与运势加成），"
                    "赢取鸡腿冲榜。"
                ),
                examples=("大乱斗 @群友", "大乱斗 @群友 奶水豚", "鸡腿榜"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("大乱斗", "奶家族大乱斗", "决斗", "抢鸡腿", "打一架", "PK", "鸡腿榜", "大乱斗榜"),
            description="与群友或随机对手进行奶家族 3 回合抢鸡腿大乱斗，或查看本群鸡腿富豪榜",
            example="大乱斗 @群友",
        ),
    )

    def __init__(self) -> None:
        self._last_brawl_by_user: dict[tuple[str, str], float] = {}

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        return bool(addressed and parse_milk_brawl_command(context.text) is not None)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        parsed_brawl = parse_milk_brawl_command(context.text)
        if parsed_brawl is None:
            return ResponsePlan()
        action, arg = parsed_brawl
        if action == "board":
            board = await runtime.run_blocking(
                runtime.store.milk_brawl_leaderboard,
                chat_id=context.chat_id,
            )
            if not board:
                await _reply_text(
                    context,
                    runtime,
                    "本群还没有大乱斗战绩，发「大乱斗 @群友」开第一场抢鸡腿吧！",
                )
                return ResponsePlan(handled=True)
            lines = [
                f"{i}. {r.display_name} · 🍗 {r.drumsticks} 根 | {r.wins}胜{r.losses}负"
                + (f"（{r.win_streak}连胜）" if r.win_streak >= 2 else "")
                for i, r in enumerate(board, start=1)
            ]
            caption = "本群奶家族大乱斗 · 鸡腿富豪榜\n" + "\n".join(lines)
            card = {
                "schema": "2.0",
                "config": {"summary": {"content": "本群奶家族大乱斗鸡腿富豪榜"}},
                "header": {
                    "template": "orange",
                    "title": {"tag": "plain_text", "content": "大乱斗 · 鸡腿富豪榜"},
                },
                "body": {"elements": [
                    {"tag": "markdown", "content": "\n".join(lines)},
                    {
                        "tag": "markdown",
                        "content": "发「大乱斗 @群友」或「抢鸡腿 @群友」随时约战！",
                    },
                ]},
            }
            await _reply_card(context, runtime, card, caption)
            return ResponsePlan(handled=True)

        now_mono = time_module.monotonic()
        cool_key = (context.chat_id, context.sender_id)
        remain = 10.0 - (now_mono - self._last_brawl_by_user.get(cool_key, 0.0))
        if remain > 0:
            await _reply_text(
                context,
                runtime,
                f"奶家族刚打完气喘吁吁呢，等 {int(remain) + 1} 秒再约下一场！",
            )
            return ResponsePlan(handled=True)
        self._last_brawl_by_user[cool_key] = now_mono

        left_label, _ = await runtime.resolve_user_label(context.sender_id, context.sender_name)
        cleaned_arg = _strip_mention_tokens(arg, context)
        mentioned_users = _mentioned_users_from_context(context, runtime)
        if mentioned_users:
            right_id, right_raw = mentioned_users[0]
            if right_raw:
                cleaned_arg = (
                    cleaned_arg.replace(f"@{right_raw}", "")
                    .replace(right_raw, "")
                    .strip()
                )
            if right_id == context.sender_id:
                await _reply_text(
                    context,
                    runtime,
                    "不能左右互搏呀！请 @ 一位群友，或直接发「大乱斗」随机匹配对手。",
                )
                return ResponsePlan(handled=True)
            right_label, _ = await runtime.resolve_user_label(right_id, right_raw)
        else:
            picked = await runtime.run_blocking(
                runtime.store.random_group_opponent,
                chat_id=context.chat_id,
                exclude_user_id=context.sender_id,
            )
            if picked is not None:
                right_id, right_label = picked
            else:
                right_id = "npc:baobaolong"
                right_label = "野生暴暴龙小分队"

        today_str = runtime.now().date().isoformat()
        left_fortune = await runtime.run_blocking(
            runtime.store.milk_fortune_on,
            chat_id=context.chat_id,
            sender_id=context.sender_id,
            day=today_str,
        )
        right_fortune = (
            await runtime.run_blocking(
                runtime.store.milk_fortune_on,
                chat_id=context.chat_id,
                sender_id=right_id,
                day=today_str,
            )
            if not right_id.startswith(("npc:", "member:"))
            else None
        )
        left_album = await runtime.run_blocking(
            runtime.store.milk_family_album,
            chat_id=context.chat_id,
            user_id=context.sender_id,
        )
        right_album = (
            await runtime.run_blocking(
                runtime.store.milk_family_album,
                chat_id=context.chat_id,
                user_id=right_id,
            )
            if not right_id.startswith(("npc:", "member:"))
            else {}
        )

        explicit_char = match_family_character_guess(cleaned_arg)
        if explicit_char:
            left_char = explicit_char
        elif left_fortune and left_fortune.lucky_companion in FAMILY_CHARACTERS:
            left_char = left_fortune.lucky_companion
        elif left_album:
            left_char = secrets.choice(tuple(left_album))
        else:
            left_char = secrets.choice(FAMILY_CHARACTERS)

        if right_fortune and right_fortune.lucky_companion in FAMILY_CHARACTERS:
            right_char = right_fortune.lucky_companion
        elif right_album:
            right_char = secrets.choice(tuple(right_album))
        else:
            right_char = secrets.choice(FAMILY_CHARACTERS)

        brawl = run_milk_brawl(
            left_id=context.sender_id,
            left_name=left_label,
            left_character=left_char,
            left_fortune_score=left_fortune.score if left_fortune else 55,
            right_id=right_id,
            right_name=right_label,
            right_character=right_char,
            right_fortune_score=right_fortune.score if right_fortune else 55,
        )
        w_rec, l_rec = await runtime.run_blocking(
            runtime.store.record_milk_brawl,
            chat_id=context.chat_id,
            winner_id=brawl.winner.user_id,
            winner_name=brawl.winner.display_name,
            loser_id=brawl.loser.user_id,
            loser_name=brawl.loser.display_name,
            reward=brawl.drumstick_reward,
        )
        vs_png = await runtime.run_blocking(
            render_brawl_vs_banner,
            left_character=brawl.left.character,
            left_name=brawl.left.display_name,
            right_character=brawl.right.character,
            right_name=brawl.right.display_name,
            winner_side=brawl.winner_side,
            asset_dir=_milk_family_dir(runtime),
        )
        streak_note = f"（🔥 {w_rec.win_streak} 连胜！）" if w_rec.win_streak >= 2 else ""
        battle_body = (
            f"**{brawl.left.display_name}**"
            f"【{brawl.left.character} · {brawl.left.skill.name}】"
            " VS "
            f"**{brawl.right.display_name}**"
            f"【{brawl.right.character} · {brawl.right.skill.name}】\n\n"
            + "\n".join(brawl.rounds)
            + f"\n\n🎭 {brawl.twist}\n"
            + f"🏆 胜者：**{brawl.winner.display_name}**"
            f"（余血 {brawl.winner.end_hp}/{brawl.winner.max_hp}）"
            + f" 赢得 🍗+{brawl.drumstick_reward} 根鸡腿！"
            f"当前鸡腿：{w_rec.drumsticks} 根{streak_note}\n"
            + f"（{brawl.loser.display_name} 余血 {brawl.loser.end_hp}/{brawl.loser.max_hp}，"
            f"当前鸡腿 {l_rec.drumsticks} 根）"
        )
        caption = f"奶家族大乱斗结果\n{battle_body.replace('**', '')}"
        if runtime.platform == "feishu":
            vs_key = await runtime.upload_feishu_card_image(vs_png)
            elements: list[dict[str, Any]] = []
            if vs_key:
                elements.append({
                    "tag": "img",
                    "img_key": vs_key,
                    "scale_type": "fit_horizontal",
                    "preview": True,
                    "alt": {
                        "tag": "plain_text",
                        "content": f"{brawl.left.character} VS {brawl.right.character}",
                    },
                })
            elements.extend([
                {"tag": "markdown", "content": battle_body},
                {
                    "tag": "markdown",
                    "content": "发「鸡腿榜」看本群富豪榜 · 发「大乱斗 @群友 奶水豚」可指定出战角色",
                },
            ])
            brawl_summary = (
                f"奶家族大乱斗：{brawl.winner.display_name}的{brawl.winner.character}获胜！"
            )
            card = {
                "schema": "2.0",
                "config": {"summary": {"content": brawl_summary}},
                "header": {
                    "template": "orange",
                    "title": {"tag": "plain_text", "content": "奶家族大乱斗"},
                },
                "body": {"elements": elements},
            }
            await _reply_card(context, runtime, card, caption)
        else:
            await _reply_image(context, runtime, vs_png, caption)
        return ResponsePlan(handled=True)


# ---- Mod 7: HallOfFameMod ----
class HallOfFameMod(BaseBotMod):
    """群聊「入典」名场面海报生成、随机回放与典中典榜 Mod。"""

    spec = ModSpec(
        mod_id="hall_of_fame",
        name="群聊入典名场面",
        category="创作",
        priority=9_964,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="入典 [原话] / 随机入典 / 入典榜",
                description="回复群友神发言或直接附原话，生成「奶家典中典」名场面海报永久收录，随时随机翻看黑历史。",
                examples=("入典 @群友 今天绝不加班", "随机入典", "入典榜"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "入典", "记小本本", "加入典中典", "收录名场面",
                "随机入典", "群聊黑历史", "黑历史", "名场面", "入典榜",
            ),
            description="收录群聊神发言并生成奶家典中典名场面海报，或随机回放/查看入典榜",
            example="入典 @群友 这句话必入典",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        return bool(addressed and parse_hall_of_fame_command(context.text) is not None)

    async def _fetch_avatar(self, runtime: BotRuntime, user_id: str | None) -> bytes | None:
        if not user_id:
            return None
        fetcher = runtime.helper("fetch_avatar_bytes")
        if callable(fetcher):
            return await fetcher(user_id)
        return None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        hof_req = parse_hall_of_fame_command(context.text)
        if hof_req is None:
            return ResponsePlan()

        if hof_req.action == "board":
            total, recent, top_authors = await runtime.run_blocking(
                runtime.store.hall_of_fame_summary,
                chat_id=context.chat_id,
            )
            if total == 0:
                await _reply_text(
                    context,
                    runtime,
                    "本群还没有入典名场面！回复一条神发言发「入典」，或直接发「入典 @群友 原话」。",
                )
                return ResponsePlan(handled=True)
            top_str = " · ".join(f"{name}({cnt}条)" for name, cnt in top_authors)
            lines = [
                f"#{item.entry_no}「{item.quote_text[:32]}"
                f"{'…' if len(item.quote_text) > 32 else ''}」"
                f"—— {item.author_milk_name or item.author_name}"
                for item in recent
            ]
            caption = (
                f"本群奶家典中典（共收录 {total} 条）\n"
                f"高频上榜：{top_str}\n\n"
                + "\n".join(lines)
                + "\n\n发「随机入典」随时翻看名场面海报！"
            )
            card = {
                "schema": "2.0",
                "config": {"summary": {"content": f"本群奶家典中典（共 {total} 条）"}},
                "header": {
                    "template": "yellow",
                    "title": {"tag": "plain_text", "content": "本群奶家典中典"},
                },
                "body": {"elements": [
                    {
                        "tag": "markdown",
                        "content": f"累计收录 **{total}** 条群聊名场面 · 高频上榜：{top_str}",
                    },
                    {"tag": "markdown", "content": "\n".join(lines)},
                    {
                        "tag": "markdown",
                        "content": "回复消息发「入典」继续收录 · 发「随机入典」随机抽取典中典海报",
                    },
                ]},
            }
            await _reply_card(context, runtime, card, caption)
            return ResponsePlan(handled=True)

        if hof_req.action == "random":
            entry = await runtime.run_blocking(
                runtime.store.random_hall_of_fame_quote,
                chat_id=context.chat_id,
            )
            if entry is None:
                await _reply_text(
                    context,
                    runtime,
                    "本群还没有入典名场面，快回复一条神发言发送「入典」开张吧！",
                )
                return ResponsePlan(handled=True)
            avatar_bytes = await self._fetch_avatar(runtime, entry.author_id)
            poster_png = await runtime.run_blocking(
                render_hall_of_fame_poster,
                quote_text=entry.quote_text,
                author_name=entry.author_name,
                author_milk_name=entry.author_milk_name,
                roast_text=entry.roast_text,
                day=entry.created_day,
                entry_no=entry.entry_no,
                avatar_bytes=avatar_bytes,
            )
            caption = (
                f"📜 群聊黑历史回放 · 第 #{entry.entry_no} 号名场面\n"
                f"「{entry.quote_text}」—— {entry.author_milk_name or entry.author_name}\n"
                f"{entry.roast_text}"
            )
            await _reply_image(
                context,
                runtime,
                poster_png,
                caption,
                as_card_on_feishu=True,
                alt=f"群聊入典名场面 #{entry.entry_no}",
            )
            return ResponsePlan(handled=True)

        # action == "enshrine"
        source_msg_id: str | None = None
        author_id = ""
        author_raw_name = ""
        quote_text = hof_req.inline_quote.strip()

        if (
            not quote_text
            and context.reply_to_message_id
            and hasattr(runtime.channel, "resolve_quoted_message")
        ):
            target = context.metadata.get("legacy_message") or context
            quoted = await runtime.channel.resolve_quoted_message(target)
            if quoted and quoted.get("text"):
                quote_text = str(quoted["text"]).strip()
                source_msg_id = str(quoted.get("message_id") or "") or None
                author_id = str(quoted.get("sender_id") or "")

        if not quote_text:
            await _reply_text(
                context,
                runtime,
                "请回复一条想收录的群聊消息并发送「入典」，或直接发送「入典 @群友 原话内容」！",
            )
            return ResponsePlan(handled=True)

        mentioned_users = _mentioned_users_from_context(context, runtime)
        if mentioned_users:
            m_id, m_name = mentioned_users[0]
            if not author_id:
                author_id = m_id
                author_raw_name = m_name or ""
            if m_name:
                quote_text = quote_text.replace(f"@{m_name}", "").strip()
        quote_text = _strip_mention_tokens(quote_text, context)

        quote_text = quote_text.strip("“”\"「」 ")
        if not quote_text:
            await _reply_text(context, runtime, "没读到要入典的文字内容，再发一次试试～")
            return ResponsePlan(handled=True)
        if len(quote_text) > 160:
            quote_text = quote_text[:159] + "…"

        if not author_id:
            author_id = context.sender_id
            author_raw_name = context.sender_name or ""

        author_milk_name, author_real_name = await runtime.resolve_user_label(
            author_id,
            author_raw_name,
        )
        roast = pick_hall_of_fame_roast()
        entry, is_new = await runtime.run_blocking(
            runtime.store.add_hall_of_fame_quote,
            chat_id=context.chat_id,
            source_message_id=source_msg_id,
            author_id=author_id,
            author_name=author_real_name,
            author_milk_name=author_milk_name,
            quote_text=quote_text,
            roast_text=roast,
            nominator_id=context.sender_id,
        )
        avatar_bytes = await self._fetch_avatar(runtime, entry.author_id)
        poster_png = await runtime.run_blocking(
            render_hall_of_fame_poster,
            quote_text=entry.quote_text,
            author_name=entry.author_name,
            author_milk_name=entry.author_milk_name,
            roast_text=entry.roast_text,
            day=entry.created_day,
            entry_no=entry.entry_no,
            avatar_bytes=avatar_bytes,
        )
        status_prefix = (
            f"📜 已永久入典！第 #{entry.entry_no} 号群聊名场面诞生！"
            if is_new
            else f"📜 这句早已封神（第 #{entry.entry_no} 号典中典），重新裱一遍！"
        )
        caption = (
            f"{status_prefix}\n"
            f"「{entry.quote_text}」—— {entry.author_milk_name or entry.author_name}\n"
            f"{entry.roast_text}"
        )
        await _reply_image(
            context,
            runtime,
            poster_png,
            caption,
            as_card_on_feishu=True,
            alt=f"群聊入典名场面 #{entry.entry_no}",
        )
        return ResponsePlan(handled=True)


__all__ = [
    "FREE_KINSHIP_ACCEPT_ACTION",
    "FREE_KINSHIP_CANCEL_ACTION",
    "FREE_KINSHIP_REJECT_ACTION",
    "HATCH_MILK_EGG_ACTION",
    "SILHOUETTE_GUESS_FIELD",
    "SILHOUETTE_NEXT_ACTION",
    "SILHOUETTE_REVEAL_ACTION",
    "FamilyAlbumMod",
    "FamilyBlindBoxMod",
    "FamilyEasterEggMod",
    "FreeKinshipMod",
    "HallOfFameMod",
    "MilkBrawlMod",
    "SilhouetteGuessMod",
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
    "build_silhouette_card",
    "parse_free_kinship_command",
    "parse_milk_brawl_command",
    "parse_milk_family_album_command",
    "parse_silhouette_command",
]
