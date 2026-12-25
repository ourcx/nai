"""经典图片与创作工具 Mod 套件。"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import httpx

from ...domain.milk_family import COLD_PERCENT, SAFE_COLD_REPLIES
from ...imaging.milk_avatar import render_milk_avatar
from ...imaging.milk_text import (
    MILK_TEXT_USAGE,
    parse_milk_meme_command,
    parse_milk_text_command,
    pick_random_meme_caption,
    render_milk_meme,
    render_milk_text,
)
from ..context import MessageContext
from ..features.base import Workload
from ..response import ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 20 * 1024 * 1024
DISPLAY_LABELS = {
    "nailong": "奶龙",
    "naiwa": "奶蛙",
    "other": "其他",
}
COMMAND_LABELS = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "其他": "other",
}
_SILENT_SEND_ERROR_CODES = frozenset({"target_revoked", "send_timeout"})

_ENTERPRISE_EMOJI_PATTERN = re.compile(r"(?:奶龙|奶蛙)表情[ \t:：]*(.*)")
_MILK_AVATAR_PATTERN = re.compile(r"(?:^|\s)(奶龙化|奶蛙化)(?:\s|$)")
_DOUYIN_TOPIC_PATTERN = re.compile(r"(?<!\S)#([^\s#，。！？、,.!?]{1,30})")
_CORRECTION_PATTERN = re.compile(r"^(?:纠正(?:为|成)?|改成|这是)\s*(奶龙|奶蛙|其他)$")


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


def is_random_milk_command(text: str) -> bool:
    return text.strip() in {"随机奶图", "来张奶图", "来张随机奶图"}


def is_hdr_milk_command(text: str) -> bool:
    return text.strip().lower() in {"hdr奶图", "hdr奶龙", "来张hdr奶图"}


def parse_milk_avatar_command(text: str) -> str | None:
    match = _MILK_AVATAR_PATTERN.search(text.strip())
    if match is None:
        return None
    return "nailong" if match.group(1) == "奶龙化" else "naiwa"


def parse_douyin_topic_request(text: str) -> tuple[str, ...]:
    """提取 @机器人消息中的 #话题；最多三项，避免一次请求过多搜索词。"""
    return tuple(
        dict.fromkeys(match.group(1) for match in _DOUYIN_TOPIC_PATTERN.finditer(text))
    )[:3]


def parse_correction_command(text: str) -> str | None:
    match = _CORRECTION_PATTERN.fullmatch(text.strip())
    return COMMAND_LABELS[match.group(1)] if match else None


async def _reply_text(runtime: BotRuntime, message: Any, text: str) -> Any:
    if runtime.reply is not None:
        return await runtime.reply(message, text)
    return await runtime.send_message(
        message.chat_id,
        {"text": text},
        {"reply_to": message.message_id},
    )


async def _maybe_cold_reply(
    mod_id: str,
    context: MessageContext,
    message: Any,
    runtime: BotRuntime,
) -> bool:
    """极低概率对纯刷图类娱乐指令触发敷衍冷回复。"""
    if (
        context.chat_type == "group"
        and await runtime.run_blocking(runtime.store.proactive_enabled, context.chat_id)
        and secrets.randbelow(100) < COLD_PERCENT
    ):
        LOGGER.info(
            "Cold reply intercepted capability=%s platform=%s",
            mod_id,
            context.platform,
        )
        await _reply_text(runtime, message, secrets.choice(SAFE_COLD_REPLIES))
        return True
    return False


# ---- Mods ----


class EnterpriseEmojiMod(BaseBotMod):
    """飞书企业自定义奶龙/奶蛙表情点播 Mod。"""

    spec = ModSpec(
        mod_id="enterprise_emoji",
        name="飞书企业奶龙表情",
        category="表情",
        priority=9_900,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶龙表情 名称 / 奶蛙表情 名称",
                description="在飞书点播已配置的企业自定义奶龙/奶蛙小表情；不填名称可查看可点播列表。",
                examples=("奶龙表情", "奶龙表情 鸡腿"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶龙表情", "奶蛙表情", "企业表情"),
            description="在飞书发送企业自定义奶龙或奶蛙小表情",
            example="奶龙表情",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if context.platform != "feishu":
            return False
        if context.metadata.get("feishu_emoji_enabled") is False:
            return False
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return False
        return _ENTERPRISE_EMOJI_PATTERN.fullmatch(context.text.strip()) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        feishu_emoji_ids: dict[str, str] = runtime.helper("feishu_emoji_ids") or {}
        if not feishu_emoji_ids:
            return ResponsePlan(handled=False)

        feishu_emoji_lookup: dict[str, str] = runtime.helper("feishu_emoji_lookup") or {
            name.casefold(): emoji_id for name, emoji_id in feishu_emoji_ids.items()
        }
        emoji_command = _ENTERPRISE_EMOJI_PATTERN.fullmatch(context.text.strip())
        if not emoji_command:
            return ResponsePlan(handled=False)

        name = emoji_command[1].strip().removeprefix("奶龙").strip()
        emoji_id = feishu_emoji_lookup.get(name.casefold())
        if emoji_id is None:
            await _reply_text(
                runtime, message, "可以点播这些小表情：" + "、".join(feishu_emoji_ids)
            )
            return ResponsePlan(handled=True)

        # 飞书富文本需要企业表情的原始 ID 字符串，避免长整数精度丢失。
        emotion = {"tag": "emotion", "emoji_type": emoji_id}
        result = await runtime.send_message(
            context.chat_id,
            {"post": {"zh_cn": {"content": [[emotion]]}}},
            {"reply_to": context.message_id},
        )
        if not result.success:
            LOGGER.warning("Feishu enterprise emoji reply failed: %s", result.error)
        return ResponsePlan(handled=True)


class RandomMilkImageMod(BaseBotMod):
    """随机奶图 Mod。"""

    spec = ModSpec(
        mod_id="random_milk_image",
        name="随机奶图",
        category="识图",
        priority=9_800,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="随机奶图 / 来张奶图",
                description="随机领取一张奶龙或奶蛙图片。",
                examples=("随机奶图", "来张奶图"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("随机奶图", "来张奶图", "来张随机奶图", "来张图", "发张奶图"),
            description="从图库随机抽取一张奶龙或奶蛙图片发送",
            example="随机奶图",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return is_random_milk_command(context.text)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        if await _maybe_cold_reply(self.mod_id, context, message, runtime):
            return ResponsePlan(handled=True)

        is_external_platform = runtime.platform != "feishu"
        asset = await runtime.run_blocking(
            runtime.store.random_milk_asset,
            external_only=is_external_platform,
        )
        if asset is None:
            await _reply_text(
                runtime, message, "图库里还没有奶图，先发张奶龙或奶蛙图片给我收录吧。"
            )
            return ResponsePlan(handled=True)

        result = (
            await runtime.send_milk_image(
                message, asset, hdr_probability=0, reply_to=True
            )
            if runtime.send_milk_image is not None
            else None
        )
        if result is None:
            await _reply_text(runtime, message, "这张奶图暂时不能发送，再试一次吧。")
        elif not result.success:
            raw_code = getattr(result.error, "code", None) if result.error is not None else None
            code_value = getattr(raw_code, "value", raw_code)
            if code_value not in _SILENT_SEND_ERROR_CODES:
                await _reply_text(runtime, message, "奶图没发出去，稍后再试试。")
        return ResponsePlan(handled=True)


class MilkAvatarMod(BaseBotMod):
    """头像奶龙化 / 奶蛙化 Mod。"""

    spec = ModSpec(
        mod_id="milk_avatar",
        name="头像奶化",
        category="创作",
        priority=9_750,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶龙化 @群友 / 奶蛙化 @群友",
                description="读取自己或被 @ 群友的头像（或回复图片），生成对应奶龙/奶蛙头像框。",
                examples=("奶龙化", "奶蛙化 @小明"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶龙化", "奶蛙化", "头像奶化", "奶龙头像", "奶蛙头像"),
            description="将自己、群友头像或指定图片套入奶龙或奶蛙头像框",
            example="奶龙化",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return False
        return parse_milk_avatar_command(context.text) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        character = parse_milk_avatar_command(context.text)
        if character is None:
            return ResponsePlan(handled=False)

        mentioned_users = _mentioned_user_ids_from_context(context, runtime)
        try:
            if runtime.platform == "feishu" or hasattr(runtime.channel, "resolve_avatar"):
                target_id = mentioned_users[0][0] if mentioned_users else context.sender_id
                avatar_url = await runtime.channel.resolve_avatar(target_id)
                if not avatar_url:
                    await _reply_text(runtime, message, "暂时拿不到这个群友的头像。")
                    return ResponsePlan(handled=True)
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(15, connect=5),
                    follow_redirects=True,
                ) as client:
                    response = await client.get(avatar_url)
                    response.raise_for_status()
                    avatar_bytes = response.content
            else:
                target = await runtime.channel.resolve_image_target(message)
                avatar_bytes = await runtime.channel.download_target(target)
                if not avatar_bytes:
                    await _reply_text(
                        runtime,
                        message,
                        "QQ 暂时拿不到群友头像，请附带图片，"
                        "或回复一张图片再发送“奶龙化/奶蛙化”。",
                    )
                    return ResponsePlan(handled=True)

            if not avatar_bytes or len(avatar_bytes) > MAX_IMAGE_BYTES:
                await _reply_text(runtime, message, "这个头像暂时无法处理。")
                return ResponsePlan(handled=True)

            image = await runtime.run_blocking(
                render_milk_avatar,
                avatar_bytes,
                character,
            )
            if runtime.reply_image is not None:
                result = await runtime.reply_image(message, image, "")
                if not result.success:
                    await _reply_text(runtime, message, "头像没发出去，稍后再试试。")
            else:
                await _reply_text(runtime, message, "头像没发出去，稍后再试试。")
        except Exception:
            LOGGER.exception("Milk avatar rendering failed")
            await _reply_text(runtime, message, "头像奶化失败，稍后再试试。")
        return ResponsePlan(handled=True)


class MilkTextMod(BaseBotMod):
    """奶峰文字生成器与奶图配字/配梗 Mod。"""

    spec = ModSpec(
        mod_id="milk_text",
        name="奶峰生成器 / 奶图梗图",
        category="创作",
        priority=9_700,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="配字 你的文案 / 配梗 / 随机梗图",
                description=(
                    "给回复的图片或随机奶图配上大字梗图；发「配梗」可让 AI 看图现编爆笑梗。"
                ),
                examples=("随机梗图", "配字 今天摸鱼", "配梗"),
            ),
            ModHelpEntry(
                command="奶峰生成器 你的文字 / 奶峰生成器 帮助",
                description=(
                    "生成奶龙/奶蛙风格的梗图或动态文字表情包；"
                    "发「奶峰生成器 帮助」查看全部参数。"
                ),
                examples=("奶峰生成器 我是奶龙", "奶峰生成器 帮助"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶峰生成器", "配字", "配梗", "随机梗图", "做梗图", "奶字"),
            description="生成奶龙/奶蛙配字梗图、AI 看图配梗或动态艺术字表情包",
            example="随机梗图",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return False
        if parse_milk_meme_command(context.text) is not None:
            return True
        try:
            return parse_milk_text_command(context.text) is not None
        except ValueError:
            return True

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        text = context.text
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        if not addressed:
            return ResponsePlan(handled=False)

        is_external_platform = runtime.platform != "feishu"

        meme_request = parse_milk_meme_command(text)
        if meme_request is not None:
            requested_role, custom_caption = meme_request
            try:
                raw_image: bytes | None = None
                effective_role = requested_role
                analysis_url: str | None = None
                allow_shared_cdn = False

                target = None
                if runtime.resolve_target_image is not None:
                    target = await runtime.resolve_target_image(message)
                elif hasattr(runtime.channel, "resolve_image_target"):
                    target = await runtime.channel.resolve_image_target(message)

                if target is not None and getattr(target, "file_key", None):
                    downloader = runtime.helper("download_target") or getattr(
                        runtime.channel, "download_target", None
                    )
                    if callable(downloader):
                        raw_image = await downloader(target)
                    analysis_url = getattr(target, "analysis_url", None)

                asset_for_meme: Any = None
                if raw_image is None:
                    asset_for_meme = await runtime.run_blocking(
                        runtime.store.random_milk_asset,
                        label=requested_role,
                        external_only=is_external_platform,
                    )
                    if asset_for_meme is None:
                        await _reply_text(
                            runtime, message, "图库里还没有可用的奶图，先发几张奶龙或奶蛙图吧！"
                        )
                        return ResponsePlan(handled=True)
                    raw_image = await runtime.run_blocking(asset_for_meme.path.read_bytes)
                    effective_role = effective_role or asset_for_meme.label
                    allow_shared_cdn = True

                caption_text = custom_caption
                if not caption_text:
                    describer = runtime.sticker_describer
                    has_target_key = bool(target is not None and getattr(target, "file_key", None))
                    if (
                        describer is not None
                        and (
                            runtime.platform == "feishu"
                            or not describer.requires_feishu_cdn
                        )
                        and (has_target_key or text.strip().startswith("配梗"))
                    ):
                        cdn_url = (
                            await runtime.resolve_analysis_image_url(
                                raw_image,
                                existing_url=analysis_url,
                                asset_id=asset_for_meme.id if asset_for_meme else None,
                                allow_shared_feishu=allow_shared_cdn,
                            )
                            if runtime.resolve_analysis_image_url is not None
                            else None
                        )
                        if cdn_url or not describer.requires_feishu_cdn:
                            caption_text = (
                                await describer.generate_meme_caption(
                                    raw_image,
                                    role=effective_role,
                                    image_url=cdn_url,
                                )
                                or ""
                            )
                    if not caption_text:
                        caption_text = pick_random_meme_caption(effective_role)

                meme_png = await runtime.run_blocking(
                    render_milk_meme,
                    raw_image,
                    caption_text,
                    role=effective_role,
                )
                LOGGER.info(
                    "Milk meme generated platform=%s role=%s bytes=%d",
                    runtime.platform,
                    effective_role,
                    len(meme_png),
                )
                reply_note = (
                    f"「{caption_text}」· 自定义发「配字 你的文案」或「随机梗图」再来一张。"
                    if not custom_caption
                    else ""
                )
                if runtime.reply_image is not None:
                    result = await runtime.reply_image(message, meme_png, reply_note)
                    if not result.success:
                        await _reply_text(runtime, message, "梗图没发出去，稍后再试试。")
                else:
                    await _reply_text(runtime, message, "梗图没发出去，稍后再试试。")
            except ValueError as error:
                await _reply_text(runtime, message, str(error))
            except Exception:
                LOGGER.exception("Milk meme render failed")
                await _reply_text(runtime, message, "梗图制作失败，稍后再试试。")
            return ResponsePlan(handled=True)

        try:
            milk_text = parse_milk_text_command(text)
        except ValueError as error:
            await _reply_text(runtime, message, str(error))
            return ResponsePlan(handled=True)

        if milk_text is None:
            return ResponsePlan(handled=False)

        if milk_text.text in {"帮助", "参数", "用法", "help"}:
            await _reply_text(runtime, message, MILK_TEXT_USAGE)
            return ResponsePlan(handled=True)

        try:
            is_sample = not milk_text.text
            want_photo = milk_text.photo != "none" or is_sample
            if want_photo:
                photo_role = (
                    milk_text.photo
                    if milk_text.photo in {"nailong", "naiwa"}
                    else (
                        milk_text.character
                        if milk_text.character in {"nailong", "naiwa"}
                        else None
                    )
                )
                asset = await runtime.run_blocking(
                    runtime.store.random_milk_asset,
                    label=photo_role,
                    external_only=is_external_platform,
                )
                if asset is not None:
                    raw_bytes = await runtime.run_blocking(asset.path.read_bytes)
                    chosen_caption = milk_text.text or pick_random_meme_caption(asset.label)
                    image = await runtime.run_blocking(
                        render_milk_meme,
                        raw_bytes,
                        chosen_caption,
                        role=asset.label,
                    )
                    caption = (
                        f"随机奶图梗图「{chosen_caption}」："
                        "自定义发「奶峰生成器 你的文字」或「配字 文案」，"
                        "查参数发「奶峰生成器 帮助」。"
                        if is_sample
                        else ""
                    )
                    if runtime.reply_image is not None:
                        result = await runtime.reply_image(message, image, caption)
                        if not result.success:
                            await _reply_text(runtime, message, "奶图梗图没发出去，稍后再试试。")
                    else:
                        await _reply_text(runtime, message, "奶图梗图没发出去，稍后再试试。")
                    return ResponsePlan(handled=True)

            if is_sample:
                milk_text = replace(milk_text, text=pick_random_meme_caption())
            if runtime.platform == "qq":
                # QQ 适配器会移除透明通道，先合成奶油底，避免透明区域变成黑底。
                milk_text = replace(milk_text, background="cream", motion="static")
            image = await runtime.run_blocking(render_milk_text, milk_text)
            caption = (
                "随机样图：自定义发「奶峰生成器 你的文字」，查参数发「奶峰生成器 帮助」。"
                if is_sample
                else ""
            )
            if runtime.reply_image is not None:
                result = await runtime.reply_image(message, image, caption)
                if not result.success:
                    await _reply_text(runtime, message, "奶字图片没发出去，稍后再试试。")
            else:
                await _reply_text(runtime, message, "奶字图片没发出去，稍后再试试。")
        except ValueError as error:
            await _reply_text(runtime, message, str(error))
        except Exception:
            LOGGER.exception("Milk text render failed")
            await _reply_text(runtime, message, "奶字制作失败，稍后再试试。")
        return ResponsePlan(handled=True)


class DouyinTopicMod(BaseBotMod):
    """抖音 #话题 视频检索 Mod。"""

    spec = ModSpec(
        mod_id="douyin_topic",
        name="抖音话题视频",
        category="识图",
        priority=9_100,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="#奶龙 / #奶蛙 / #话题",
                description="@机器人后发送 #话题，搜到抖音视频后返回链接。",
                examples=("#奶龙", "#奶蛙"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("#奶龙", "#奶蛙", "抖音视频", "来点视频"),
            description="根据 #话题 搜索并返回一条抖音相关视频链接",
            example="#奶龙",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return bool(context.mentioned_bot and parse_douyin_topic_request(context.text))

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        requested_topics = parse_douyin_topic_request(context.text)
        if not requested_topics:
            return ResponsePlan(handled=False)

        cached_douyin_videos = runtime.helper("cached_douyin_videos")
        videos = (
            await cached_douyin_videos(requested_topics)
            if callable(cached_douyin_videos)
            else []
        )
        if not videos:
            await _reply_text(runtime, message, "这个话题暂时没有找到可用视频，换个 #话题 试试。")
            return ResponsePlan(handled=True)

        choose_video = runtime.helper("choose_douyin_video")
        if callable(choose_video):
            video = choose_video(videos, keywords=requested_topics)
        else:
            video = secrets.choice(videos)
        await _reply_text(runtime, message, f"来点#{video.keyword}：{video.url}")
        return ResponsePlan(handled=True)


class HdrMilkImageMod(BaseBotMod):
    """HDR 高亮奶图 Mod。"""

    spec = ModSpec(
        mod_id="hdr_milk_image",
        name="HDR 奶图",
        category="识图",
        priority=9_000,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="HDR奶图",
                description="获取一张静态高亮奶图。亮度效果取决于客户端和屏幕。",
                examples=("HDR奶图", "来张HDR奶图"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("HDR奶图", "HDR奶龙", "来张HDR奶图", "高亮奶图"),
            description="发送一张静态 HDR 高亮版随机奶图",
            example="HDR奶图",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return is_hdr_milk_command(context.text)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        if await _maybe_cold_reply(self.mod_id, context, message, runtime):
            return ResponsePlan(handled=True)

        is_external_platform = runtime.platform != "feishu"
        asset = await runtime.run_blocking(
            runtime.store.random_milk_asset,
            external_only=is_external_platform,
        )
        if asset and runtime.send_milk_image is not None:
            await runtime.send_milk_image(
                message, asset, hdr_probability=1.0, reply_to=True
            )
        else:
            await _reply_text(runtime, message, "还没有可用奶图，先发几张奶龙或奶蛙吧。")
        return ResponsePlan(handled=True)


class WeirdImageMod(BaseBotMod):
    """标怪图 / 取消怪图 Mod。"""

    spec = ModSpec(
        mod_id="weird_image",
        name="怪图池标记",
        category="识图",
        priority=8_900,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="标怪图 / 取消怪图",
                description="先回复一张已识别的图片，再发送对应指令，把它加入或移出怪图池。",
                examples=("标怪图", "取消怪图"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("标怪图", "取消怪图", "加入怪图池"),
            description="回复一张已收录奶图，将其加入或移出怪图池",
            example="标怪图",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return context.text.strip() in {"标怪图", "取消怪图"}

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        if not reference_id:
            await _reply_text(runtime, message, "请回复一张奶图，再发“标怪图”或“取消怪图”。")
            return ResponsePlan(handled=True)

        weird = context.text.strip() == "标怪图"
        asset = await runtime.run_blocking(
            runtime.store.mark_weird_reference, reference_id, weird
        )
        if asset is None:
            await _reply_text(
                runtime, message, "没找到这张奶图，请先发给我识别，再回复图片标记。"
            )
        else:
            action = "已加入怪图池" if weird else "已移出怪图池"
            await _reply_text(runtime, message, f"图鉴 #{asset.id:04d} {action}。")
        return ResponsePlan(handled=True)


class ImageCorrectionMod(BaseBotMod):
    """人工纠正图片识别分类 Mod。"""

    spec = ModSpec(
        mod_id="image_correction",
        name="识图纠错",
        category="识图",
        priority=8_800,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="纠正为奶龙 / 纠正为奶蛙 / 纠正为其他",
                description="先回复原图或机器人接龙图，再发送正确分类，纠正识别结果。",
                examples=("纠正为奶龙", "纠正为奶蛙", "纠正为其他"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("纠正为奶龙", "纠正为奶蛙", "纠正为其他", "改成奶龙", "改成奶蛙"),
            description="回复已识别的图片，将其分类人工纠正为奶龙、奶蛙或其他",
            example="纠正为奶龙",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return parse_correction_command(context.text) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        corrected_label = parse_correction_command(context.text)
        if not corrected_label:
            return ResponsePlan(handled=False)

        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        if not reference_id:
            await _reply_text(
                runtime, message, "请回复原图片或我的接龙图片，再发送“纠正为奶龙/奶蛙/其他”。"
            )
            return ResponsePlan(handled=True)

        correction = await runtime.run_blocking(
            runtime.store.correct_label,
            reference_id,
            corrected_label,
        )
        if not correction:
            await _reply_text(
                runtime, message, "没有找到这张图的识别记录，请重新发送图片后再纠正。"
            )
            return ResponsePlan(handled=True)

        if correction.new_label in {"nailong", "naiwa"} and runtime.services is not None:
            runtime.services.notify_catalog_changed()

        display_label = DISPLAY_LABELS[correction.new_label]
        if correction.old_label == correction.new_label:
            reply_text = f"已确认：图鉴 #{correction.asset_id:04d} 是{display_label}。"
        else:
            old_label = DISPLAY_LABELS[correction.old_label]
            reply_text = (
                f"已纠正：图鉴 #{correction.asset_id:04d} "
                f"从{old_label}改为{display_label}。"
            )
        await _reply_text(runtime, message, reply_text)
        return ResponsePlan(handled=True)


__all__ = [
    "DouyinTopicMod",
    "EnterpriseEmojiMod",
    "HdrMilkImageMod",
    "ImageCorrectionMod",
    "MilkAvatarMod",
    "MilkTextMod",
    "RandomMilkImageMod",
    "WeirdImageMod",
    "is_hdr_milk_command",
    "is_random_milk_command",
    "parse_correction_command",
    "parse_douyin_topic_request",
    "parse_milk_avatar_command",
]
