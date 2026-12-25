"""经典奶家族与奶签 Mod 套件：奶家人配对、赐名/取奶名、今日奶运/收藏册、QQ 接奶、奶家人点名。"""

from __future__ import annotations

import io
import logging
import re
import secrets
from collections.abc import Iterator
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx
from PIL import Image

from ...domain.meme_remix import (
    MILK_NAME_MEME_COMBINATIONS,
    MILK_NAME_MEME_SEEDS,
    meme_milk_name,
)
from ...domain.milk_fortune import FORTUNE_FACES, FORTUNE_SETS
from ...domain.milk_name_long_words import (
    MILK_NAME_CHARACTERS,
    MILK_NAME_FOREIGN,
    MILK_NAME_PREFIXES,
    MILK_NAME_TITLES,
)
from ...domain.milk_name_words import (
    MILK_NAME_ANIMALS,
    MILK_NAME_LONG_PERCENT,
    MILK_NAME_MAX_LENGTH,
    MILK_NAME_SUFFIXES,
    MILK_NAME_VARIANTS,
)
from ..context import MessageContext
from ..features.base import Workload
from ..response import ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec
from .quote_mod import quote_attribution

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 20 * 1024 * 1024
LEGACY_NAME_FALLBACKS = frozenset({"神秘奶友", "新朋友"})

_MILK_PAIR_PATTERN = re.compile(
    r"(?:奶家人\s*配对(?:\s*换一个)?|配对\s*换一个|换一个)"
)
_MILK_NAME_COLLOQUIAL_PATTERN = re.compile(
    r"(?:给我|帮我|替我|我要|我想|来个|再)?"
    r"(?:换|改|重抽|重新取|重新起|重新赐|赐|取|起)"
    r"(?:一?个)?(?:新)?(?:奶名|名)"
)
_CUSTOM_MILK_NAME_PATTERN = re.compile(r"取奶名(?:\s+|[：:]\s*)(.*)", re.DOTALL)
_FORTUNE_COLLECTION_PATTERN = re.compile(
    r"(奶签收藏册|收藏册|奶签历史|奶签详情)(?:\s+(.*))?"
)


# ---- Pure helpers & parsers ----


def _message_or_context(context: MessageContext) -> Any:
    return context.metadata.get("legacy_message") or context


def _raw_parent_id(message: Any) -> str | None:
    raw_value = getattr(message, "raw", None)
    raw = raw_value if isinstance(raw_value, dict) else {}
    nested = raw.get("message")
    if isinstance(nested, dict) and nested.get("parent_id"):
        return nested["parent_id"]
    parent_id = raw.get("parent_id")
    return parent_id if isinstance(parent_id, str) and parent_id else None


def _has_direct_image(context: MessageContext) -> bool:
    legacy = context.metadata.get("legacy_message")
    resources = getattr(legacy, "resources", None) if legacy is not None else context.resources
    return any(
        getattr(resource, "type", None) in {"image", "sticker"}
        for resource in (resources or ())
    )


def _mentioned_user_ids_from_context(
    context: MessageContext,
    runtime: BotRuntime | None = None,
) -> list[tuple[str, str | None]]:
    legacy = context.metadata.get("legacy_message")
    if runtime is not None and legacy is not None:
        helper = runtime.helper("mentioned_user_ids")
        if callable(helper):
            return list(helper(legacy, body_text=context.text))

    source = legacy if legacy is not None else context
    users: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    mentioned_bot = bool(getattr(source, "mentioned_bot", False))
    visible_text = context.text if mentioned_bot else None
    mentions = tuple(getattr(source, "mentions", ()) or ())
    for mention in mentions:
        uid = getattr(mention, "open_id", None) or getattr(mention, "user_id", None)
        name = getattr(mention, "name", None)
        if (
            not isinstance(uid, str)
            or not uid
            or getattr(mention, "is_bot", False)
            or (mentioned_bot and len(mentions) == 1)
            or (
                visible_text is not None
                and isinstance(name, str)
                and name
                and name not in visible_text
            )
            or uid in seen
        ):
            continue
        seen.add(uid)
        users.append((uid, name if isinstance(name, str) and name else None))
    return users


def is_milk_pair_command(text: str) -> bool:
    return _MILK_PAIR_PATTERN.fullmatch(text.strip()) is not None


def is_milk_name_grant_for_other_command(text: str) -> bool:
    """只认“给某人求赐名”，避免普通 @ 群友时意外替对方换名。"""
    compact = "".join(text.split())
    return "给" in compact and compact.endswith("求赐名")


def parse_custom_milk_name_command(text: str) -> str | None:
    """识别自选名字命令；保留名字内空格，单独发送命令时返回空串提示用法。"""
    stripped = text.strip()
    if stripped == "取奶名":
        return ""
    match = _CUSTOM_MILK_NAME_PATTERN.fullmatch(stripped)
    return match.group(1).strip() if match else None


def is_milk_name_command(text: str) -> bool:
    compact = "".join(text.split())
    if compact == "求赐名":
        return True
    if not compact or len(compact) > 28 or "@" in compact:
        return False
    if compact.startswith("取奶名") or is_milk_name_grant_for_other_command(text):
        return False
    return bool(
        _MILK_NAME_COLLOQUIAL_PATTERN.search(compact)
        and ("奶名" in compact or "赐" in compact)
    )


def is_milk_fortune_command(text: str) -> bool:
    return text.strip() in {"今日奶运", "奶运", "奶龙签", "奶蛙签", "抽奶签"}


def parse_fortune_collection_command(text: str) -> tuple[str, str] | None:
    match = _FORTUNE_COLLECTION_PATTERN.fullmatch(text.strip())
    return (match[1], (match[2] or "").strip()) if match else None


def milk_nickname_variants(display_name: str) -> tuple[str, ...]:
    """奶字可以替换任意位置，也可以加在名字前后；已有奶字保留主体。"""
    name = "".join(display_name.split())
    if not name:
        return ()
    if "奶" in name:
        return (name,)
    if len(name) == 1:
        return (f"奶{name}",)
    replaced = (
        "".join("奶" if index == chosen else char for index, char in enumerate(name))
        for chosen in range(len(name))
    )
    return tuple(dict.fromkeys((*replaced, f"奶{name}", f"{name}奶")))


def make_milk_name(display_name: str) -> str | None:
    variants = milk_nickname_variants(display_name)
    return secrets.choice(variants) if variants else None


def milk_name_options(
    original_name: str,
    *,
    meme_titles: tuple[str, ...] = (),
    meme_names: tuple[str, ...] = (),
) -> Iterator[str]:
    if not milk_nickname_variants(original_name):
        raise ValueError("Original name must not be empty")
    seen: set[str] = set()
    if (meme_titles or meme_names) and secrets.randbelow(100) < 35:
        meme_candidates = list(dict.fromkeys((*map(meme_milk_name, meme_titles), *meme_names)))
        secrets.SystemRandom().shuffle(meme_candidates)
        seen.update(meme_candidates)
        yield from meme_candidates
    long_form = secrets.randbelow(100) < MILK_NAME_LONG_PERCENT
    styles = (
        ("prefix", "foreign", "foreign_milk", "title", "title_name")
        if long_form
        else ("animal", "suffix", "nickname", "variant")
    )
    for _ in range(96):
        style = secrets.choice(styles)
        if long_form:
            base_name = make_milk_name(original_name)
            if style == "prefix":
                candidate = f"{secrets.choice(MILK_NAME_PREFIXES)} {base_name}"
            elif style == "foreign":
                candidate = (
                    f"{secrets.choice(MILK_NAME_FOREIGN)}·"
                    f"{secrets.choice(MILK_NAME_CHARACTERS)}·{base_name}"
                )
            elif style == "foreign_milk":
                candidate = (
                    f"{secrets.choice(MILK_NAME_FOREIGN)}·"
                    f"{secrets.choice(MILK_NAME_TITLES)}"
                )
            elif style == "title":
                candidate = secrets.choice(MILK_NAME_TITLES)
            else:
                candidate = f"{secrets.choice(MILK_NAME_TITLES)}·{base_name}"
        elif style == "animal":
            candidate = secrets.choice(MILK_NAME_ANIMALS)
        elif style == "suffix":
            candidate = secrets.choice(MILK_NAME_SUFFIXES)
        elif style == "nickname":
            candidate = make_milk_name(original_name)
            if candidate is None or not 2 <= len(candidate) <= MILK_NAME_MAX_LENGTH:
                candidate = secrets.choice(MILK_NAME_VARIANTS)
        else:
            candidate = secrets.choice(MILK_NAME_VARIANTS)
        if candidate not in seen:
            seen.add(candidate)
            yield candidate


def format_milk_family_check(display_name: str, member: Any | None) -> str:
    if member is None:
        return f"{display_name} 还没被我认到是奶家人，先在群里冒个泡吧。"
    return f"{display_name} 是奶家人，接一张奶图。"


def format_milk_name_grant(
    original_name: str,
    milk_name: str,
    *,
    original_name_known: bool = True,
) -> str:
    mapping = (
        f"{original_name} → {milk_name}，已经记住啦。"
        if original_name_known
        else "奶名已经记住啦。"
    )
    return (
        f"你的奶名是「{milk_name}」🥛\n"
        f"{mapping}\n"
        "想换一个，再求赐名就行。"
    )


def format_milk_name_for_other(
    display_name: str,
    milk_name: str,
    *,
    existing: bool,
) -> str:
    if existing:
        return f"{display_name} 是奶家人，是你【{milk_name}】。"
    return f"{display_name} 已入奶籍，奶名是【{milk_name}】。"


def format_milk_name_speech(milk_name: str) -> str:
    return secrets.choice(
        (
            f"奶龙赐名！从今天起，你的奶名就是，{milk_name}！",
            f"鸡腿敲章，奶籍生效！以后就叫你，{milk_name}！",
            f"奶龙认真想了一下，决定赐你奶名，{milk_name}！",
            f"欢迎加入奶家人！你的新名字是，{milk_name}！",
            f"天线灵光一闪！奶龙宣布你正式获封，{milk_name}！",
            f"小七已经帮你写进奶家族花名册啦，以后你就是，{milk_name}！",
            f"拍拍圆肚肚，好运大放送！从今往后就叫你，{milk_name}！",
            f"全群奶家人鼓掌欢迎，新登场的这位名叫，{milk_name}！",
            f"奶龙嚼完半根鸡腿想出的神仙好名，请签收，{milk_name}！",
            f"含奶量质检通过！今日特赐闪亮奶名，{milk_name}！",
        )
    )


def format_milk_fortune(
    fortune: Any,
    *,
    day: str,
    milk_name: str | None = None,
    quote_text: str | None = None,
    quote_source: str | None = None,
) -> str:
    headline = f"{milk_name}，{fortune.headline}" if milk_name else fortune.headline
    quote = ""
    if quote_text:
        quote = f"今日语录：{quote_text}\n"
        if quote_source:
            quote += f"{quote_source}\n"
        quote += "\n"
    extras: list[str] = []
    if fortune.keyword:
        extras.append(f"关键词：{fortune.keyword}")
    if fortune.mood:
        extras.append(f"今日状态：{fortune.mood}")
    if fortune.lucky_companion:
        extras.append(f"守护奶家人：{fortune.lucky_companion}")
    if fortune.lucky_color:
        extras.append(f"幸运色：{fortune.lucky_color}")
    extra_block = ("\n".join(extras) + "\n") if extras else ""
    message_line = f"签语：{fortune.message}\n" if fortune.message else ""
    return (
        f"今日奶运：{fortune.title}\n"
        f"{day} · {fortune.character}签 · {fortune.set_name}「{fortune.face}」\n"
        f"{headline}\n\n"
        f"{quote}"
        f"奶气值 {fortune.score} · 接梗力 {fortune.banter} · "
        f"{fortune.special_luck_label} {fortune.special_luck}\n"
        f"宜：{fortune.good}\n"
        f"忌：{fortune.avoid}\n"
        f"幸运物：{fortune.lucky_item}\n"
        f"{extra_block}"
        f"{message_line}\n"
        f"今日小事件：{fortune.daily_event}\n\n"
        "已存入本群收藏册 · 同一天结果固定 · 仅供娱乐"
    )


def format_fortune_collection(
    collection: Any,
    *,
    history: bool = False,
    milk_name: str | None = None,
) -> str:
    title = "奶签历史" if history else "奶签收藏册"
    greeting = f"\n{milk_name}，这是你的奶签收藏。" if milk_name else ""
    if not collection.total:
        return f"{title}{greeting}\n还没有收藏的奶签。发送「今日奶运」，抽到的签会自动保存。"
    lines = [
        f"{title}{greeting}",
        f"累计抽签 {collection.total} 天 · 签面 {len(collection.faces)}/{len(FORTUNE_FACES)}",
        f"当前连签 {collection.streak} 天 · 最长连签 {collection.longest_streak} 天",
        "",
    ]
    if not history:
        for name, faces in FORTUNE_SETS.items():
            collected = [face for face in faces if face in collection.faces]
            missing = [face for face in faces if face not in collection.faces]
            lines.append(f"{name} {len(collected)}/{len(faces)}")
            lines.append("已收：" + ("、".join(collected) or "暂无"))
            if missing:
                lines.append("待收：" + "、".join(missing))
            lines.append("")
        badges = []
        if collection.longest_streak >= 3:
            badges.append("三日奶友")
        if collection.longest_streak >= 7:
            badges.append("一周不掉奶")
        if collection.longest_streak >= 30:
            badges.append("满月奶友")
        badges.extend(f"{name}集齐" for name in collection.completed_sets)
        lines.extend(["收藏徽章：" + ("、".join(badges) or "继续抽签，集签面或连签可解锁。"), ""])
    lines.append(f"最近奶签 · 第 {collection.page}/{collection.pages} 页")
    lines.extend(
        f"{entry.day}  {entry.fortune.face} · {entry.fortune.title} · {entry.fortune.score} 分"
        for entry in collection.entries
    )
    lines.extend(["", "发送「奶签历史 2」翻页；「奶签详情 2026-11-04」回看完整签文。"])
    return "\n".join(lines)


async def _current_milk_name_options(runtime: BotRuntime) -> Any:
    helper = runtime.helper("current_milk_name_options")
    if callable(helper):
        return await helper()
    titles = await runtime.run_blocking(runtime.store.meme_name_materials, limit=60)
    return partial(
        milk_name_options,
        meme_titles=(*titles, *MILK_NAME_MEME_SEEDS),
        meme_names=MILK_NAME_MEME_COMBINATIONS,
    )


async def _fortune_milk_name(
    context: MessageContext,
    message: Any,
    runtime: BotRuntime,
) -> str:
    """直接喊已登记的奶名；首次抽签分配一次，普通抽签不触发换名或额外发图。"""
    helper = runtime.helper("fortune_milk_name")
    if callable(helper):
        return await helper(message)
    assigned = await runtime.run_blocking(runtime.store.milk_name_for_user, context.sender_id)
    if assigned is not None:
        return assigned.milk_name
    member = await runtime.run_blocking(runtime.store.milk_family_member, context.sender_id)
    display_name = (
        context.sender_name
        or (member.display_name if member else None)
        or ""
    ).strip()
    name_known = bool(display_name and display_name not in LEGACY_NAME_FALLBACKS)
    original_name = display_name if name_known else "神秘奶友"
    assigned = await runtime.run_blocking(
        runtime.store.assign_milk_name,
        context.sender_id,
        original_name=original_name,
        milk_name=make_milk_name(original_name),
        name_options=await _current_milk_name_options(runtime),
        original_name_known=name_known,
        replace_existing=False,
    )
    return assigned.milk_name


async def _reply_text(runtime: BotRuntime, message: Any, text: str) -> Any:
    if runtime.reply is not None:
        return await runtime.reply(message, text)
    return await runtime.send_message(
        message.chat_id,
        {"text": text},
        {"reply_to": message.message_id},
    )


async def _reply_card(
    runtime: BotRuntime,
    message: Any,
    card: dict[str, Any],
    fallback_text: str,
) -> Any:
    if runtime.reply_card is not None:
        return await runtime.reply_card(message, card, fallback_text)
    return await runtime.send_message(
        message.chat_id,
        {"card": card, "text": fallback_text},
        {"reply_to": message.message_id},
    )


async def _reply_with_speech(
    runtime: BotRuntime,
    message: Any,
    text: str,
    speech_text: str,
) -> Any:
    helper = runtime.helper("reply_with_speech")
    if callable(helper):
        return await helper(message, text, speech_text)
    return await _reply_text(runtime, message, text)


def _fallback_simple_card(title: str, summary: str, body_text: str) -> dict[str, Any]:
    return {
        "schema": "2.0",
        "config": {"summary": {"content": summary[:60]}},
        "header": {"template": "orange", "title": {"tag": "plain_text", "content": title}},
        "body": {"elements": [{"tag": "markdown", "content": body_text}]},
    }


# ---- Mods ----


class MilkPairMod(BaseBotMod):
    """今日奶家人配对 Mod。"""

    spec = ModSpec(
        mod_id="milk_pair",
        name="奶家人配对",
        category="奶名",
        priority=9_960,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶家人配对 / 配对换一个",
                description=(
                    "从本群已登记成员里抽一位搭子，返回对方头像、双方奶名和今日默契度。"
                    "当天结果固定，每天可发送「配对换一个」换一次。"
                ),
                examples=("奶家人配对", "配对换一个"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶家人配对", "配对", "找搭子", "今日搭子", "配对换一个", "换一个"),
            description="在群里抽取今日奶家人配对搭子与默契度，或每日重抽一次",
            example="奶家人配对",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return is_milk_pair_command(context.text)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        reroll = "换" in context.text
        if context.chat_type != "group":
            await _reply_text(runtime, message, "奶家人配对要在群里玩。")
            return ResponsePlan(handled=True)

        family_member_ids = runtime.helper("family_member_ids")
        if not isinstance(family_member_ids, dict):
            family_member_ids = {}
        ids = family_member_ids.setdefault(context.chat_id, {})
        try:
            members = await runtime.channel.get_chat_members(context.chat_id)
            await runtime.run_blocking(
                runtime.store.record_milk_family_members,
                [(member.id, member.name) for member in members],
                chat_id=context.chat_id,
            )
            ids.update(
                {runtime.store.identity_hash(member.id): member.id for member in members}
            )
        except Exception:
            LOGGER.warning("Pair member lookup unavailable; using registered members")

        own_name = await _fortune_milk_name(context, message, runtime)
        pair = await runtime.run_blocking(
            runtime.store.daily_milk_pair,
            context.chat_id,
            context.sender_id,
            name_options=await _current_milk_name_options(runtime),
            reroll=reroll,
        )
        if pair is None:
            await _reply_text(runtime, message, "本群还没有其他登记过的奶家人，喊个群友来冒泡吧。")
            return ResponsePlan(handled=True)

        caption = (
            f"今日奶家人配对\n{own_name} × {pair['partner_name']}\n"
            f"今日默契度：{pair['compatibility']}%\n"
            "当天结果固定，发送「配对换一个」每天可换一次。"
        )
        if pair["notice"]:
            caption += f"\n{pair['notice']}"

        avatar = pair["avatar"]
        partner_id = ids.get(pair["partner_hash"])

        if runtime.platform == "feishu":
            columns = []
            for user_id, name in (
                (context.sender_id, own_name),
                (partner_id, pair["partner_name"]),
            ):
                elements: list[dict[str, Any]] = []
                if user_id:
                    raw_uid = (
                        runtime.channel.scope.raw("user", user_id)
                        if hasattr(runtime.channel, "scope")
                        else user_id
                    )
                    elements.append(
                        {
                            "tag": "person",
                            "user_id": raw_uid,
                            "show_avatar": True,
                            "show_name": True,
                            "size": "large",
                        }
                    )
                elements.append(
                    {"tag": "markdown", "content": name, "text_size": "heading"}
                )
                columns.append(
                    {"tag": "column", "width": "weighted", "weight": 1, "elements": elements}
                )
            card_elements: list[dict[str, Any]] = [
                {"tag": "column_set", "columns": columns},
                {"tag": "markdown", "content": f"**今日默契度：{pair['compatibility']}%**"},
                {"tag": "markdown", "content": "当天结果固定，每天可发送「配对换一个」换一次"},
            ]
            if pair["notice"]:
                card_elements.append({"tag": "markdown", "content": pair["notice"]})
            card = {
                "schema": "2.0",
                "config": {
                    "summary": {
                        "content": (
                            f"{own_name} × {pair['partner_name']}，"
                            f"默契度 {pair['compatibility']}%"
                        )
                    }
                },
                "header": {
                    "template": "green",
                    "title": {"tag": "plain_text", "content": "今日奶家人配对"},
                },
                "body": {"elements": card_elements},
            }
            await _reply_card(runtime, message, card, caption)
            return ResponsePlan(handled=True)

        async def _download_avatar(user_id: str | None) -> bytes | None:
            if not user_id or not hasattr(runtime.channel, "resolve_avatar"):
                return None
            try:
                url = await runtime.channel.resolve_avatar(user_id)
                if not url:
                    return None
                async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                    response = await client.get(url)
                    response.raise_for_status()
                    if len(response.content) <= MAX_IMAGE_BYTES:
                        with Image.open(io.BytesIO(response.content)) as image:
                            image.verify()
                        return response.content
            except Exception:
                LOGGER.warning("Pair avatar unavailable")
            return None

        if avatar is None and partner_id:
            avatar = await _download_avatar(partner_id)
            if avatar:
                await runtime.run_blocking(
                    runtime.store.save_milk_member_avatar,
                    context.chat_id,
                    pair["partner_hash"],
                    avatar,
                )

        if runtime.platform == "qq":
            own_avatar = await _download_avatar(context.sender_id)
            if own_avatar:
                await runtime.run_blocking(
                    runtime.store.save_milk_member_avatar,
                    context.chat_id,
                    runtime.store.identity_hash(context.sender_id),
                    own_avatar,
                )
            qq_avatars = tuple(img for img in (own_avatar, avatar) if img)
            await runtime.send_message(
                context.chat_id,
                {"text": caption, "card": {}, "visual_avatars": qq_avatars},
                {"reply_to": context.message_id},
            )
            return ResponsePlan(handled=True)

        if avatar and runtime.reply_image is not None:
            result = await runtime.reply_image(message, avatar, caption)
            if result.success:
                return ResponsePlan(handled=True)
        await _reply_text(runtime, message, caption + "\n对方头像暂时拿不到，先认认奶名吧。")
        return ResponsePlan(handled=True)


class MilkNameForOtherMod(BaseBotMod):
    """替群友求赐名 Mod。"""

    spec = ModSpec(
        mod_id="milk_name_for_other",
        name="替群友求赐名",
        category="奶名",
        priority=9_600,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="给 @群友 求赐名",
                description="在群里 @机器人 并 @群友，替对方随机重抽一个不撞名的奶名。",
                examples=("给 @小明 求赐名",),
            ),
        ),
        ai_cues=ModAITool(
            cues=("给群友求赐名", "帮他求赐名", "替群友赐名"),
            description="在群里替被 @ 的群友随机分配或重抽奶名",
            example="给 @群友 求赐名",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if not context.mentioned_bot:
            return False
        if parse_custom_milk_name_command(context.text) is not None:
            return False
        if not is_milk_name_grant_for_other_command(context.text):
            return False
        return bool(_mentioned_user_ids_from_context(context))

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        mentioned_users = _mentioned_user_ids_from_context(context, runtime)
        if not mentioned_users:
            return ResponsePlan(handled=False)

        user_id, mention_name = mentioned_users[0]
        existing = await runtime.run_blocking(runtime.store.milk_name_for_user, user_id)
        already_named = existing is not None
        member = await runtime.run_blocking(runtime.store.milk_family_member, user_id)
        display_name = mention_name or (
            member.display_name if member and member.display_name else None
        )
        if not display_name:
            display_name = await runtime.channel.resolve(user_id, fallback="这位奶友")
        display_name = display_name.strip() or "这位奶友"
        if existing is None:
            await runtime.run_blocking(
                runtime.store.record_milk_family_member,
                user_id,
                display_name=display_name,
            )
        existing = await runtime.run_blocking(
            runtime.store.assign_milk_name,
            user_id,
            original_name=display_name,
            milk_name=make_milk_name(display_name),
            name_options=await _current_milk_name_options(runtime),
        )
        await _reply_with_speech(
            runtime,
            message,
            format_milk_name_for_other(
                display_name, existing.milk_name, existing=already_named
            ),
            format_milk_name_speech(existing.milk_name),
        )
        req_image = runtime.helper("request_milk_name_image")
        if callable(req_image):
            await req_image(message, existing.milk_name)
        return ResponsePlan(handled=True)


class MilkNameMod(BaseBotMod):
    """本人求赐名与自选取奶名 Mod。"""

    spec = ModSpec(
        mod_id="milk_name",
        name="求赐名 / 取奶名",
        category="奶名",
        priority=9_500,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="取奶名 奶狗",
                description="把「奶狗」换成你想要的名字。自选奶名每 7 天可以成功一次。",
                examples=("取奶名 奶狗",),
            ),
            ModHelpEntry(
                command="求赐名",
                description="随机换一个奶名，不限次数。",
                examples=("求赐名", "给我换个奶名"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("求赐名", "取奶名", "换奶名", "改奶名", "赐名", "随机取名"),
            description="为自己随机分配/更换奶名，或自选专属奶名（每 7 天一次）",
            example="求赐名",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if not (context.mentioned_bot or context.chat_type != "group"):
            return False
        return (
            is_milk_name_command(context.text)
            or parse_custom_milk_name_command(context.text) is not None
        )

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        custom_milk_name = parse_custom_milk_name_command(context.text)

        if custom_milk_name == "":
            await _reply_text(
                runtime, message, "发送「取奶名 奶狗」，把奶狗换成你想要的名字就行。"
            )
            return ResponsePlan(handled=True)
        if not context.sender_id:
            command = "取奶名 你想要的名字" if custom_milk_name is not None else "求赐名"
            await _reply_text(
                runtime, message, f"暂时拿不到你的身份，请重新发送「{command}」试试。"
            )
            return ResponsePlan(handled=True)

        assigned = await runtime.run_blocking(
            runtime.store.milk_name_for_user, context.sender_id
        )
        name_known = assigned is not None and assigned.original_name_known
        if name_known:
            display_name = assigned.original_name
        else:
            member = await runtime.run_blocking(
                runtime.store.milk_family_member, context.sender_id
            )
            display_name = context.sender_name or (
                member.display_name
                if member and member.display_name not in LEGACY_NAME_FALLBACKS
                else None
            )
            display_name = display_name.strip() if display_name else ""
            if not display_name:
                try:
                    display_name = await runtime.channel.resolve(
                        context.sender_id, fallback=""
                    )
                except Exception:
                    instance_id = getattr(
                        getattr(runtime.channel, "scope", None), "instance_id", "unknown"
                    )
                    LOGGER.warning("Milk name lookup failed instance=%s", instance_id)
                display_name = display_name.strip() if isinstance(display_name, str) else ""
            name_known = bool(display_name)
            if name_known:
                await runtime.run_blocking(
                    runtime.store.record_milk_family_member,
                    context.sender_id,
                    display_name=display_name,
                )
            else:
                display_name = "神秘奶友"

        try:
            assigned = await runtime.run_blocking(
                runtime.store.assign_milk_name,
                context.sender_id,
                original_name=display_name,
                milk_name=(
                    custom_milk_name
                    if custom_milk_name is not None
                    else make_milk_name(display_name)
                ),
                name_options=(
                    None
                    if custom_milk_name is not None
                    else await _current_milk_name_options(runtime)
                ),
                original_name_known=name_known,
                exact_name=custom_milk_name is not None,
                weekly_limit=custom_milk_name is not None,
            )
        except ValueError as error:
            if custom_milk_name is None:
                raise
            await _reply_text(runtime, message, str(error))
            return ResponsePlan(handled=True)

        if custom_milk_name is not None:
            if runtime.platform == "qq":
                await runtime.send_message(
                    context.chat_id,
                    {
                        "card": {},
                        "text": (
                            "奶名证书\n"
                            "专属自选奶名已登记\n"
                            f"当前奶名：{assigned.milk_name}\n"
                            "提示：「取奶名」每 7 天可成功一次，/求赐名 不限次数。"
                        ),
                    },
                    {"reply_to": context.message_id},
                )
            else:
                await _reply_text(
                    runtime,
                    message,
                    f"你的奶名是「{assigned.milk_name}」，已经记住啦。\n"
                    "以后抽奶签就喊这个名字。「取奶名」每 7 天成功一次，"
                    "「求赐名」可无限次随机换名。",
                )
        elif runtime.platform == "qq":
            origin_line = (
                f"原昵称：{assigned.original_name}\n"
                if assigned.original_name_known
                else ""
            )
            await runtime.send_message(
                context.chat_id,
                {
                    "card": {},
                    "text": (
                        "奶名证书\n"
                        "已为你分配专属奶名\n"
                        f"{origin_line}"
                        f"新奶名：{assigned.milk_name}\n"
                        "提示：想换一个，再发 /求赐名 就行（不限次数）。"
                    ),
                },
                {"reply_to": context.message_id},
            )
        else:
            await _reply_with_speech(
                runtime,
                message,
                format_milk_name_grant(
                    assigned.original_name,
                    assigned.milk_name,
                    original_name_known=assigned.original_name_known,
                ),
                format_milk_name_speech(assigned.milk_name),
            )
        return ResponsePlan(handled=True)


class MilkFortuneMod(BaseBotMod):
    """今日奶运、奶签收藏册、奶签历史与奶签详情 Mod。"""

    spec = ModSpec(
        mod_id="milk_fortune",
        name="今日奶运与奶签收藏",
        category="奶签",
        priority=9_400,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="今日奶运",
                description="抽取今天的奶签，并附一条今日语录。同一天结果不变，第二天零点更新。",
                examples=("今日奶运", "抽奶签"),
            ),
            ModHelpEntry(
                command="奶签收藏册 / 奶签历史 2 / 奶签详情 2026-11-04",
                description=(
                    f"查看已抽到的签面（共 {len(FORTUNE_FACES)} 张）、套装、连签徽章、"
                    "翻页回看历史或查看指定日期完整签文。"
                ),
                examples=("奶签收藏册", "奶签历史 2", "奶签详情 2026-11-04"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "今日奶运",
                "奶运",
                "奶龙签",
                "奶蛙签",
                "抽奶签",
                "奶签收藏册",
                "收藏册",
                "奶签历史",
                "奶签详情",
            ),
            description="抽取今日奶运日签，或查看奶签收藏册、历史翻页与指定日期签文详情",
            example="今日奶运",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return bool(
            is_milk_fortune_command(context.text)
            or parse_fortune_collection_command(context.text)
        )

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        if not context.sender_id:
            await _reply_text(runtime, message, "暂时拿不到你的身份，请重新发送奶签命令。")
            return ResponsePlan(handled=True)

        day = runtime.now().date().isoformat()
        build_fortune_card = runtime.helper("build_milk_fortune_card")

        if is_milk_fortune_command(context.text):
            fortune = await runtime.run_blocking(
                runtime.store.draw_milk_fortune,
                chat_id=context.chat_id,
                sender_id=context.sender_id,
                day=day,
            )
            quote = await runtime.run_blocking(
                runtime.store.daily_quote,
                chat_id=context.chat_id,
                sender_id=context.sender_id,
                day=day,
                character=fortune.character,
            )
            quote_text = quote.text if quote else None
            quote_source = (
                quote_attribution(source=quote.source, speaker=quote.speaker)
                if quote
                else None
            )
            milk_name = await _fortune_milk_name(context, message, runtime)
            fallback_text = format_milk_fortune(
                fortune,
                day=day,
                milk_name=milk_name,
                quote_text=quote_text,
                quote_source=quote_source,
            )
            card = (
                build_fortune_card(
                    fortune,
                    day=day,
                    milk_name=milk_name,
                    quote_text=quote_text,
                    quote_source=quote_source,
                )
                if callable(build_fortune_card)
                else _fallback_simple_card(
                    f"今日奶运：{fortune.title}",
                    f"今日奶运 {fortune.score} 分，称号是{fortune.title}",
                    fallback_text,
                )
            )
            await _reply_card(runtime, message, card, fallback_text)
            return ResponsePlan(handled=True)

        collection_command = parse_fortune_collection_command(context.text)
        if collection_command is None:
            return ResponsePlan(handled=False)

        command, argument = collection_command
        if command == "奶签详情":
            try:
                requested_day = datetime.strptime(argument, "%Y-%m-%d").date().isoformat()
            except ValueError:
                await _reply_text(
                    runtime, message, "请发送「奶签详情 2026-11-04」，日期格式为 年-月-日。"
                )
                return ResponsePlan(handled=True)
            fortune = await runtime.run_blocking(
                runtime.store.milk_fortune_on,
                chat_id=context.chat_id,
                sender_id=context.sender_id,
                day=requested_day,
            )
            if fortune is None:
                await _reply_text(
                    runtime, message, "那天没有收藏奶签。发送「奶签历史」查看已收藏的日期。"
                )
            else:
                milk_name = await _fortune_milk_name(context, message, runtime)
                fallback_text = format_milk_fortune(
                    fortune, day=requested_day, milk_name=milk_name
                ).replace("今日奶运：", "奶签回看：", 1)
                card = (
                    build_fortune_card(
                        fortune,
                        day=requested_day,
                        historical=True,
                        milk_name=milk_name,
                    )
                    if callable(build_fortune_card)
                    else _fallback_simple_card(
                        f"奶签回看：{fortune.title}",
                        f"今日奶运 {fortune.score} 分，称号是{fortune.title}",
                        fallback_text,
                    )
                )
                await _reply_card(runtime, message, card, fallback_text)
            return ResponsePlan(handled=True)

        if argument and (
            not re.fullmatch(r"[0-9]{1,5}", argument)
            or not 1 <= int(argument) <= 10000
        ):
            await _reply_text(runtime, message, "页码请填 1 到 10000，例如「奶签历史 2」。")
            return ResponsePlan(handled=True)

        collection = await runtime.run_blocking(
            runtime.store.milk_fortune_collection,
            chat_id=context.chat_id,
            sender_id=context.sender_id,
            today=day,
            page=int(argument or "1"),
        )
        if collection.page > collection.pages:
            await _reply_text(
                runtime,
                message,
                f"目前共 {collection.pages} 页，请发送「奶签历史 1」回看。",
            )
            return ResponsePlan(handled=True)

        milk_name = await _fortune_milk_name(context, message, runtime)
        summary = format_fortune_collection(
            collection,
            history=command == "奶签历史",
            milk_name=milk_name,
        )
        handdrawn_card = runtime.helper("handdrawn_card")
        theme_panel = runtime.helper("theme_panel")
        if callable(handdrawn_card) and callable(theme_panel):
            card = handdrawn_card(
                summary=summary.splitlines()[0],
                pill="奶签收藏",
                title=summary.splitlines()[0],
                subtitle="只展示你在当前聊天中收藏的奶签",
                elements=[
                    theme_panel(
                        [(line, "on_panel", False) for line in paragraph.splitlines()]
                    )
                    for paragraph in "\n".join(summary.splitlines()[1:]).split("\n\n")
                    if paragraph
                ],
            )
        else:
            card = _fallback_simple_card(
                summary.splitlines()[0],
                summary.splitlines()[0],
                summary,
            )
        await _reply_card(runtime, message, card, summary)
        return ResponsePlan(handled=True)


class QQMilkFamilyMod(BaseBotMod):
    """QQ 专属接奶 / 奶家人领图 Mod。"""

    spec = ModSpec(
        mod_id="qq_milk_family",
        name="QQ 奶家人接奶",
        category="奶名",
        priority=9_300,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="接奶 / 奶家人",
                description="在 QQ 群里 @机器人 发送「接奶」或「奶家人」，随机领一张奶图。",
                examples=("接奶", "奶家人"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("接奶", "奶家人"),
            description="在 QQ 群中 @机器人 发送接奶或奶家人领取随机奶图",
            example="接奶",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return bool(
            context.platform == "qq"
            and context.mentioned_bot
            and context.text.strip() in {"接奶", "奶家人"}
            and not _has_direct_image(context)
        )

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        is_external_platform = runtime.platform != "feishu"
        member = await runtime.run_blocking(
            runtime.store.milk_family_member, context.sender_id
        )
        display_name = (
            context.sender_name
            or (member.display_name if member and member.display_name else None)
            or "奶友"
        )
        asset = await runtime.run_blocking(
            runtime.store.random_milk_asset,
            external_only=is_external_platform,
        )
        if asset and runtime.send_milk_image is not None:
            await runtime.send_milk_image(
                message,
                asset,
                hdr_probability=0,
                reply_to=True,
                caption=f"{display_name}，奶家人接奶！🥛",
            )
        else:
            await _reply_text(
                runtime,
                message,
                f"{display_name}，你已经是奶家人啦！"
                "图鉴里还没有奶图，先发张奶龙或奶蛙图片给我收录吧。",
            )
        return ResponsePlan(handled=True)


class MilkFamilyLookupMod(BaseBotMod):
    """@机器人 并 @群友 查看奶家人身份与奶名 Mod。"""

    spec = ModSpec(
        mod_id="milk_family_lookup",
        name="查看群友奶名",
        category="奶名",
        priority=9_200,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="@我 @群友",
                description="在群里同时 @机器人 和某位群友，查询对方是否已入奶籍以及 TA 的奶名。",
                examples=("@我 @小明",),
            ),
        ),
        ai_cues=ModAITool(
            cues=("查奶名", "看群友奶名", "是不是奶家人"),
            description="查询被 @ 的群友是否已入奶籍并展示其奶名",
            example="@我 @群友",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if not context.mentioned_bot:
            return False
        if _has_direct_image(context):
            return False
        legacy = context.metadata.get("legacy_message")
        if context.reply_to_message_id or (legacy is not None and _raw_parent_id(legacy)):
            return False
        return bool(_mentioned_user_ids_from_context(context))

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        mentioned_users = _mentioned_user_ids_from_context(context, runtime)
        if not mentioned_users:
            return ResponsePlan(handled=False)

        user_id, mention_name = mentioned_users[0]
        member = await runtime.run_blocking(runtime.store.milk_family_member, user_id)
        display_name = mention_name or (
            member.display_name if member and member.display_name else None
        )
        if not display_name:
            display_name = await runtime.channel.resolve(user_id, fallback="这位奶友")
        if member is None:
            await _reply_text(runtime, message, format_milk_family_check(display_name, None))
            return ResponsePlan(handled=True)

        assigned = await runtime.run_blocking(runtime.store.milk_name_for_user, user_id)
        if assigned is None:
            assigned = await runtime.run_blocking(
                runtime.store.assign_milk_name,
                user_id,
                original_name=display_name,
                milk_name=make_milk_name(display_name),
                name_options=await _current_milk_name_options(runtime),
            )
        await _reply_text(
            runtime,
            message,
            format_milk_name_for_other(display_name, assigned.milk_name, existing=True),
        )
        req_image = runtime.helper("request_milk_name_image")
        if callable(req_image):
            await req_image(message, assigned.milk_name)
        return ResponsePlan(handled=True)


__all__ = [
    "MilkFamilyLookupMod",
    "MilkFortuneMod",
    "MilkNameForOtherMod",
    "MilkNameMod",
    "MilkPairMod",
    "QQMilkFamilyMod",
    "format_fortune_collection",
    "format_milk_family_check",
    "format_milk_fortune",
    "format_milk_name_for_other",
    "format_milk_name_grant",
    "format_milk_name_speech",
    "is_milk_fortune_command",
    "is_milk_name_command",
    "is_milk_name_grant_for_other_command",
    "is_milk_pair_command",
    "make_milk_name",
    "milk_name_options",
    "milk_nickname_variants",
    "parse_custom_milk_name_command",
    "parse_fortune_collection_command",
]
