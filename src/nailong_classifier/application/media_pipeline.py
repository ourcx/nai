"""媒体识别、奶图接龙、社交链接导入、入群欢迎与群初始化流水线。"""

from __future__ import annotations

import asyncio
import io
import logging
import secrets
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from PIL import Image

from ..adapters.base import ErrorCode, ImageTarget, MembersAdded
from ..classification.milk import combined_milk_concentration
from ..classification.model import Prediction
from ..domain.milk_kinship import pick_milk_kinship_dialogue
from ..imaging.hdr import DEFAULT_HDR_PEAK_NITS, random_milk_image_content
from ..imaging.image_fingerprint import find_duplicate, try_content_hash
from ..integrations.mention_chat import choose_chat_reply, select_mention_reply
from ..integrations.social_media import SocialMediaError, iter_social_images
from ..persistence.storage import AssetRecord, ObservationRecord
from .dispatch import ResponseBundle
from .inference_dispatch import InferenceTaskDegraded
from .runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 20 * 1024 * 1024
DISPLAY_LABELS = {
    "nailong": "奶龙",
    "naiwa": "奶蛙",
    "other": "其他",
}


def transcode_fallback_image(path: Path) -> bytes | None:
    """原图上传失败（如 .bin/MPO/异常 WebP 或超限）时转码成兼容 JPEG 兜底发送。"""
    try:
        with Image.open(path) as image:
            image.seek(0)
            frame = image.convert("RGBA")
            frame.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            background = Image.new("RGBA", frame.size, "white")
            merged = Image.alpha_composite(background, frame).convert("RGB")
            output = io.BytesIO()
            merged.save(output, format="JPEG", quality=90)
            return output.getvalue()
    except (OSError, ValueError):
        return None


def gif_recognition_frame(image_bytes: bytes) -> bytes:
    """GIF 用中间帧识别，避免封面或透明过渡帧导致漏识别；保存时仍保留原图。"""
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            if getattr(image, "n_frames", 1) <= 1:
                return image_bytes
            image.seek(image.n_frames // 2)
            frame = image.convert("RGBA")
            background = Image.new("RGBA", frame.size, "white")
            background.alpha_composite(frame)
            output = io.BytesIO()
            background.convert("RGB").save(output, format="JPEG", quality=95)
            return output.getvalue()
    except (OSError, ValueError):
        return image_bytes


def should_reply_media_error(*, mentioned_bot: bool, chat_type: str) -> bool:
    """群聊里没 @ 机器人的图片属于自动识别，出错时只记日志，避免在群里刷报错。"""
    return mentioned_bot or chat_type == "p2p"


def media_response_mode(
    *,
    mentioned_bot: bool,
    chat_type: str,
    label: str,
) -> Literal["prediction", "chain", "silent"]:
    if mentioned_bot:
        return "prediction"
    if label in {"nailong", "naiwa"}:
        return "chain"
    if chat_type == "p2p":
        return "prediction"
    return "silent"


def format_chain_caption(observation: ObservationRecord) -> str:
    if observation.asset.label == "nailong":
        if observation.is_new_asset and observation.asset.origin == "collected":
            return f"奶龙接上了，新收录图鉴 #{observation.asset.id:04d}。"
        return "奶龙接上了。"
    return "奶蛙接上了。"


async def _reply_text(runtime: BotRuntime, message: Any, text: str) -> Any:
    if runtime.reply is not None:
        return await runtime.reply(message, text)
    return await runtime.send_message(
        message.chat_id,
        {"text": text},
        {"reply_to": message.message_id},
    )


async def _reply_card_or_text(
    runtime: BotRuntime,
    message: Any,
    card: dict[str, Any] | None,
    fallback_text: str,
) -> Any:
    if card is not None and runtime.reply_card is not None:
        return await runtime.reply_card(message, card, fallback_text)
    return await _reply_text(runtime, message, fallback_text)


# ---------------------------------------------------------------------------
# 1. 奶图统一发送入口
# ---------------------------------------------------------------------------


async def send_milk_image(
    runtime: BotRuntime,
    message: Any,
    asset: AssetRecord,
    *,
    hdr_probability: float,
    reply_to: bool,
    caption: str | None = None,
) -> Any:
    """接龙、主动推送、随机奶图和手动 HDR 奶图共用发送入口。"""
    is_asset_allowed = runtime.helper("is_asset_allowed_for_channel")
    if is_asset_allowed is not None and not await is_asset_allowed(asset):
        return None
    if not asset.path.is_file() or asset.path.stat().st_size == 0:
        LOGGER.warning("Milk image file missing or empty asset_id=%d path=%s", asset.id, asset.path)
        return None
    doubao_detector = runtime.helper("doubao_detector")
    inference_dispatcher = runtime.helper("inference_dispatcher")
    if doubao_detector and inference_dispatcher is not None:
        try:
            doubao_prediction = await inference_dispatcher.detect_doubao_path(
                asset.path,
                message_id=message.message_id,
                chat_id=message.chat_id,
                user_id=message.sender_id,
            )
        except InferenceTaskDegraded:
            return None
        if doubao_prediction.detected:
            LOGGER.warning(
                "Blocked bot asset with Doubao asset_id=%d confidence=%.3f",
                asset.id,
                doubao_prediction.confidence,
            )
            return None

    peak_nits = getattr(runtime.args, "hdr_peak_nits", DEFAULT_HDR_PEAK_NITS)
    content = await runtime.run_blocking(
        random_milk_image_content,
        asset.path,
        probability=hdr_probability,
        peak_nits=peak_nits,
    )
    is_derived = isinstance(content["image"]["source"], bytes)
    effect = "hdr" if is_derived else "original"
    if is_derived and runtime.platform == "feishu":
        content["image"]["presentation"] = "card"
    if caption and not is_derived:
        content["caption"] = caption
    options = {"reply_to": message.message_id} if reply_to else None
    result = await runtime.send_message(message.chat_id, content, options)
    # 衍生图上传失败时只回退一次原图；原图上传失败（如异常格式/超限）转码成兼容 JPEG 重试一次。
    if (
        not result.success
        and result.error
        and result.error.code == ErrorCode.UPLOAD_FAILED
    ):
        if is_derived:
            LOGGER.warning(
                "Derived image upload failed, falling back to original asset_id=%d",
                asset.id,
            )
            fallback_content: dict[str, Any] = {"image": {"source": str(asset.path)}}
            if caption:
                fallback_content["caption"] = caption
            result = await runtime.send_message(message.chat_id, fallback_content, options)
            is_derived = False
        else:
            transcoded = await runtime.run_blocking(transcode_fallback_image, asset.path)
            if transcoded:
                LOGGER.warning(
                    "Original image upload failed, retrying transcoded JPEG asset_id=%d",
                    asset.id,
                )
                fallback_content = {"image": {"source": transcoded}}
                if caption:
                    fallback_content["caption"] = caption
                result = await runtime.send_message(message.chat_id, fallback_content, options)

    if result.success:
        if result.message_id:
            await runtime.run_blocking(
                runtime.store.record_chain_reply,
                chat_id=message.chat_id,
                label=asset.label,
                asset_id=asset.id,
                response_message_id=result.message_id,
            )
        LOGGER.info(
            "Milk image sent chat_hash=%s asset_id=%d flash_gif=%s hdr_jpeg=%s message_id=%s",
            runtime.store.identity_hash(message.chat_id),
            asset.id,
            is_derived and effect == "flash",
            is_derived and effect == "hdr",
            result.message_id,
        )
    elif result.error and result.error.code == ErrorCode.TARGET_REVOKED:
        await runtime.run_blocking(runtime.store.deactivate_chat, message.chat_id)
    else:
        LOGGER.error(
            "Milk image send failed asset_id=%d effect=%s error=%s",
            asset.id,
            effect if is_derived else "original",
            result.error,
        )
    return result


# ---------------------------------------------------------------------------
# 2. @识别结果与奶图接龙
# ---------------------------------------------------------------------------


async def reply_mention_result(
    runtime: BotRuntime,
    message: Any,
    observation: ObservationRecord,
    prediction: Prediction,
) -> Any:
    """发送 @机器人 识别卡片并关联回复消息 ID。"""
    rarity = None
    if observation.asset.label in {"nailong", "naiwa"}:
        rarity = await runtime.run_blocking(runtime.store.asset_rarity, observation.asset.id)
    format_mention_reply = runtime.helper("format_mention_reply")
    build_prediction_card = runtime.helper("build_prediction_card")
    if format_mention_reply is not None:
        fallback_text = format_mention_reply(observation, prediction, rarity)
    else:
        label = DISPLAY_LABELS.get(prediction.label, prediction.label)
        fallback_text = f"识别结果：{label}。置信度 {prediction.confidence:.1%}。"
    card = (
        build_prediction_card(observation, prediction, rarity)
        if build_prediction_card is not None
        else None
    )
    result = await _reply_card_or_text(runtime, message, card, fallback_text)
    if result.success and result.message_id:
        await runtime.run_blocking(
            runtime.store.attach_response,
            observation.id,
            result.message_id,
        )
    return result


async def continue_chain(
    runtime: BotRuntime,
    message: Any,
    observation: ObservationRecord,
    prediction: Prediction,
    *,
    include_prediction: bool = False,
) -> None:
    """在开启主动互动或被 @ 时执行奶龙/奶蛙接龙。"""
    if not message.mentioned_bot and not await runtime.run_blocking(
        runtime.store.proactive_enabled,
        message.chat_id,
    ):
        return
    chain_lock = runtime.helper("chain_lock") or runtime.chat_lock("__chain__")
    is_external_platform = runtime.platform != "feishu"
    format_mention_reply = runtime.helper("format_mention_reply")
    format_prediction = runtime.helper("format_prediction")
    reply_mention_fn = runtime.helper("reply_mention_result")

    async with chain_lock:
        chain_selector = (
            getattr(runtime.services, "chain_selector", None) if runtime.services else None
        )
        if chain_selector is not None:
            reply_asset = await runtime.run_blocking(
                chain_selector.select,
                observation.asset,
                message.chat_id,
                external_only=is_external_platform,
            )
        else:
            reply_asset = await runtime.run_blocking(
                runtime.store.next_chain_asset,
                chat_id=message.chat_id,
                label=observation.asset.label,
                exclude_sha256=observation.asset.sha256,
                external_only=is_external_platform,
            )
        if not reply_asset:
            LOGGER.warning("No reply asset available for label=%s", observation.asset.label)
            if message.mentioned_bot:
                if include_prediction:
                    if reply_mention_fn is not None:
                        await reply_mention_fn(message, observation, prediction)
                    else:
                        await reply_mention_result(runtime, message, observation, prediction)
                else:
                    text = (
                        format_prediction(prediction)
                        if format_prediction is not None
                        else f"识别结果：{DISPLAY_LABELS.get(prediction.label, prediction.label)}。"
                    )
                    await _reply_text(runtime, message, text)
            return

        caption = format_chain_caption(observation)
        if include_prediction:
            rarity = await runtime.run_blocking(runtime.store.asset_rarity, observation.asset.id)
            if format_mention_reply is not None:
                caption += "\n" + format_mention_reply(observation, prediction, rarity)
            if runtime.platform == "qq":
                caption += "\n输入 / 可一键抽签、开盲盒、听奶蛙大笑"
        if runtime.send_milk_image is not None:
            result = await runtime.send_milk_image(
                message,
                reply_asset,
                hdr_probability=0,
                reply_to=True,
                caption=caption,
            )
        else:
            result = await send_milk_image(
                runtime,
                message,
                reply_asset,
                hdr_probability=0,
                reply_to=True,
                caption=caption,
            )
        if result and result.success and result.message_id:
            await runtime.run_blocking(
                runtime.store.attach_response,
                observation.id,
                result.message_id,
            )


# ---------------------------------------------------------------------------
# 3. 社交链接导入
# ---------------------------------------------------------------------------


async def import_social_link(
    runtime: BotRuntime,
    message: Any,
    url: str,
    *,
    announce: bool = True,
) -> None:
    """用户明确分享链接才解析；逐图识别、收录，文档仍走原有去重与重试流程。"""
    social_import_lock = (
        runtime.helper("social_import_lock") or runtime.chat_lock("__social_import__")
    )
    doubao_detector = runtime.helper("doubao_detector")
    inference_dispatcher = runtime.helper("inference_dispatcher")

    async with social_import_lock:
        if announce:
            await _reply_text(
                runtime,
                message,
                "正在读取图片或抽取视频画面并识别奶蛙、奶龙，稍等一下。",
            )
        images = iter_social_images(
            url,
            douyin_cookie_file=getattr(runtime.args, "douyin_cookie_file", None),
            xiaohongshu_cookie_file=getattr(runtime.args, "xiaohongshu_cookie_file", None),
            share_text=message.body_text or message.content_text,
        )
        counts: Counter[str] = Counter()
        known_hashes: dict[str, str] = {}
        error_text = ""
        try:
            while (image := await runtime.run_blocking(next, images, None)) is not None:
                counts.update(["processed"])
                if not image.content:
                    counts.update(["failed"])
                    continue
                fingerprint = await runtime.run_blocking(try_content_hash, image.content)
                if fingerprint and find_duplicate(fingerprint, known_hashes):
                    counts.update(["duplicate"])
                    continue
                if fingerprint:
                    known_hashes[image.source_key] = fingerprint
                try:
                    if doubao_detector and inference_dispatcher is not None:
                        guard = await inference_dispatcher.detect_doubao_bytes(
                            image.content,
                            message_id=f"{message.message_id}:{image.source_key}:guard",
                            chat_id=message.chat_id,
                            user_id=message.sender_id,
                        )
                        if guard.detected:
                            counts.update(["filtered"])
                            continue
                    prediction = await inference_dispatcher.predict_bytes(
                        image.content,
                        message_id=f"{message.message_id}:{image.source_key}",
                        chat_id=message.chat_id,
                        user_id=message.sender_id,
                    )
                    if not prediction.accepted or prediction.label not in {"nailong", "naiwa"}:
                        counts.update(["filtered"])
                        continue
                    observation = await runtime.run_blocking(
                        runtime.store.record_observation,
                        image_bytes=image.content,
                        source_message_id=f"{message.message_id}:social:{image.source_key}",
                        chat_id=message.chat_id,
                        chat_type=message.chat_type,
                        sender_id=message.sender_id,
                        discoverer_name=message.sender_name,
                        predicted_label=prediction.label,
                        confidence=prediction.confidence,
                        accepted=True,
                        promote_seed=True,
                    )
                    if observation.asset.label not in {"nailong", "naiwa"}:
                        counts.update(["filtered"])
                        continue
                    counts.update([observation.asset.label])
                    if observation.is_new_asset:
                        counts.update(["new"])
                    if runtime.services is not None:
                        runtime.services.notify_catalog_changed()
                except Exception:
                    LOGGER.exception("Social image recognition failed kind=%s", image.kind)
                    counts.update(["failed"])
        except SocialMediaError as exc:
            error_text = str(exc)
        finally:
            await runtime.run_blocking(images.close)

        if error_text and not counts["processed"]:
            await _reply_text(runtime, message, error_text)
            return
        lines = [
            f"链接识别：处理 {counts['processed']} 张图片或视频帧，"
            f"奶蛙 {counts['naiwa']} 张，奶龙 {counts['nailong']} 张，"
            f"新收录 {counts['new']} 张。",
        ]
        if counts["duplicate"]:
            lines.append(f"跳过 {counts['duplicate']} 张重复或近重复图。")
        if counts["filtered"]:
            lines.append(f"{counts['filtered']} 张未通过奶图识别或豆包过滤，不收录。")
        if counts["failed"]:
            lines.append(f"{counts['failed']} 张下载或识别失败，其他图片已继续处理。")
        if counts["naiwa"] or counts["nailong"]:
            has_sync_events = bool(
                runtime.services and getattr(runtime.services, "catalog_sync_events", None)
            )
            lines.append(
                "已进入图鉴文档同步队列，重复图片不会再插入。"
                if has_sync_events
                else "已存入图库；当前未配置图鉴文档同步。"
            )
            catalog_document_id = getattr(runtime.args, "catalog_document_id", None)
            if catalog_document_id:
                lines.append(f"https://bytedance.feishu.cn/docx/{catalog_document_id}")
        if error_text:
            lines.append(error_text)
        await _reply_text(runtime, message, "\n".join(lines))


# ---------------------------------------------------------------------------
# 4. 媒体识别与兜底闲聊流水线
# ---------------------------------------------------------------------------


def _resolve_feature_router(runtime: BotRuntime) -> Any:
    getter = runtime.helper("get_feature_router")
    if callable(getter):
        return getter()
    return runtime.helper("feature_router")


async def handle_media_message(runtime: BotRuntime, message: Any) -> None:
    """处理图片/表情识别、无图时的 AI Mod 分流与兜底闲聊/帮助提示。"""
    resolve_target_fn = (
        runtime.resolve_target_image
        or runtime.helper("resolve_image_target")
        or runtime.channel.resolve_image_target
    )
    target = await resolve_target_fn(message)
    if target.reason == "quote_unavailable":
        if message.mentioned_bot:
            await _reply_text(
                runtime,
                message,
                "暂时无法读取被回复的历史消息，请直接发送图片后再试。",
            )
        return

    if not target.file_key:
        if message.mentioned_bot or message.chat_type == "p2p":
            text = message.body_text or message.content_text
            reply_usage = runtime.helper("reply_usage")
            if (
                message.mentioned_bot
                and message.chat_type in {"group", "topic"}
                and message.raw_content_type in {"text", "post"}
                and not message.resources
            ):
                now_for_ai = runtime.now()
                active_mod_registry = runtime.helper("active_mod_registry")
                mod_catalog = (
                    active_mod_registry.export_ai_catalog(now=now_for_ai)
                    if active_mod_registry is not None
                    else ()
                )
                active_ai_dispatcher = runtime.ai_dispatcher
                feature_router = _resolve_feature_router(runtime)
                build_message_context = runtime.helper("build_message_context")
                execute_response_plan = runtime.helper("execute_response_plan")
                if (
                    text.strip()
                    and active_ai_dispatcher is not None
                    and feature_router is not None
                    and build_message_context is not None
                    and execute_response_plan is not None
                ):
                    decision = await active_ai_dispatcher.decide(
                        text,
                        now=now_for_ai,
                    )
                    if decision.action == "invoke" and decision.command:
                        synth_ctx = active_ai_dispatcher.build_synthetic_context(
                            build_message_context(message),
                            decision.command,
                            mod_id=decision.mod_id,
                        )
                        selected_handler = feature_router.registry.select(synth_ctx)
                        if (
                            selected_handler is not None
                            and selected_handler.name
                            not in {"media_recognition", "proactive_content"}
                        ):
                            synth_plan = await selected_handler.handle(synth_ctx)
                            if synth_plan.handled:
                                await execute_response_plan(synth_ctx, synth_plan)
                                return

                excluded_group: set[str] = set()
                if runtime.platform == "qq":
                    excluded_group.add("奶蛙大赛")
                suggest_command = runtime.helper("suggest_command")
                if (
                    text.strip()
                    and suggest_command is not None
                    and suggest_command(
                        text,
                        exclude_commands=excluded_group,
                        min_score=0.78,
                    )
                ):
                    if reply_usage is not None:
                        await reply_usage(message, unknown_command=True)
                else:
                    try:
                        should_chat = choose_chat_reply(text, mod_catalog=mod_catalog)
                    except TypeError:
                        should_chat = choose_chat_reply()
                    if should_chat:
                        recent_mention_replies = runtime.helper("recent_mention_replies")
                        history = (
                            recent_mention_replies(message.chat_id)
                            if recent_mention_replies is not None
                            else []
                        )
                        record = await runtime.run_blocking(
                            runtime.store.random_quote,
                            text[:40],
                        )
                        selected = await select_mention_reply(
                            text,
                            record.text if record else "",
                            tuple(history),
                            group_pairing=message.chat_type == "group",
                            allow_guess=True,
                            persona="naiwa" if runtime.platform == "qq" else "nailong",
                            mod_catalog=mod_catalog,
                        )
                        if selected.play and not await runtime.run_blocking(
                            runtime.store.claim_mention_play,
                            message.message_id,
                        ):
                            return
                        if (await _reply_text(runtime, message, selected.text)).success:
                            history.append(selected.text)
                        if selected.play:
                            run_invited_play = runtime.helper("run_invited_play")
                            if run_invited_play is not None:
                                await run_invited_play(message, selected.play)
                    elif reply_usage is not None:
                        await reply_usage(message)
            elif reply_usage is not None:
                await reply_usage(message, unknown_command=bool(text.strip()))
        return

    reply_error = should_reply_media_error(
        mentioned_bot=message.mentioned_bot,
        chat_type=message.chat_type,
    )
    download_fn = runtime.helper("download_target") or runtime.channel.download_target
    image_bytes = await download_fn(target)
    if not image_bytes:
        LOGGER.warning(
            "Failed to download resource kind=%s message_id=%s",
            target.resource_type,
            target.message_id,
        )
        if not reply_error:
            return
        if target.resource_type == "sticker":
            await _reply_text(
                runtime,
                message,
                "这张表情暂时拿不到图像数据。请把它保存或转发成普通图片后再试。",
            )
        else:
            await _reply_text(runtime, message, "图片下载失败，请重新发送。")
        return

    if len(image_bytes) > MAX_IMAGE_BYTES:
        LOGGER.warning(
            "Skipping oversized resource bytes=%d message_id=%s",
            len(image_bytes),
            target.message_id,
        )
        if reply_error:
            await _reply_text(runtime, message, "图片超过 20 MB，暂时无法识别。")
        return

    recognition_bytes = await runtime.run_blocking(gif_recognition_frame, image_bytes)
    doubao_detector = runtime.helper("doubao_detector")
    inference_dispatcher = runtime.helper("inference_dispatcher")
    try:
        doubao_prediction = (
            await inference_dispatcher.detect_doubao_bytes(
                recognition_bytes,
                message_id=target.message_id or message.message_id,
                chat_id=message.chat_id,
                user_id=message.sender_id,
            )
            if doubao_detector and inference_dispatcher is not None
            else None
        )
        prediction = await inference_dispatcher.predict_bytes(
            recognition_bytes,
            message_id=target.message_id or message.message_id,
            chat_id=message.chat_id,
            user_id=message.sender_id,
        )
    except InferenceTaskDegraded:
        if reply_error:
            await _reply_text(runtime, message, "当前识图任务较多，文字功能正常，请稍后再试。")
        return

    format_prediction = runtime.helper("format_prediction")
    format_concentration = runtime.helper("format_concentration")
    milk_concentration_fn = runtime.helper("milk_concentration")

    if doubao_prediction and doubao_prediction.detected:
        LOGGER.warning(
            "Rejected Doubao image chat_hash=%s message_id=%s confidence=%.3f",
            runtime.store.identity_hash(message.chat_id),
            target.message_id or message.message_id,
            doubao_prediction.confidence,
        )
        if reply_error:
            pred_text = (
                format_prediction(prediction)
                if format_prediction is not None
                else f"识别结果：{DISPLAY_LABELS.get(prediction.label, prediction.label)}。"
            )
            concentration = (
                milk_concentration_fn(prediction)
                if milk_concentration_fn is not None
                else combined_milk_concentration(prediction.scores, prediction.yellow_ratio)
            )
            conc_text = (
                format_concentration(prediction)
                if format_concentration is not None
                else f"本图奶含量 {concentration}%"
            )
            fallback_text = (
                f"{pred_text}\n"
                f"{conc_text}\n"
                "豆包过滤器认为这张图疑似含豆包，本次不收录图鉴。"
            )
            build_doubao_rejected_card = runtime.helper("build_doubao_rejected_card")
            card: dict[str, Any] | None = None
            if build_doubao_rejected_card is not None:
                card = build_doubao_rejected_card(prediction, concentration)
            else:
                handdrawn_card = runtime.helper("handdrawn_card")
                theme_highlights = runtime.helper("theme_highlights")
                theme_panel = runtime.helper("theme_panel")
                if handdrawn_card and theme_highlights and theme_panel:
                    card = handdrawn_card(
                        summary=f"疑似含豆包，本次不收录图鉴；奶含量 {concentration}%",
                        pill="AI 识别",
                        title="这张图疑似含豆包",
                        subtitle=(
                            f"最高候选：{DISPLAY_LABELS.get(prediction.label, prediction.label)}"
                        ),
                        elements=[
                            theme_highlights(
                                [
                                    (
                                        "模型置信度",
                                        f"{prediction.confidence:.1%}",
                                        "accent",
                                        "on_accent",
                                    ),
                                    ("奶含量", f"{concentration}%", "accent_2", "on_accent_2"),
                                ]
                            ),
                            theme_panel(
                                [
                                    (
                                        "豆包过滤器认为这张图疑似含豆包，本次不收录图鉴。",
                                        "on_panel",
                                        True,
                                    ),
                                ]
                            ),
                        ],
                    )
            await _reply_card_or_text(runtime, message, card, fallback_text)
        return

    discoverer_name = message.sender_name
    if not discoverer_name:
        contact_resolver = runtime.helper("contact_resolver")
        if contact_resolver is not None:
            discoverer_name = await contact_resolver.resolve(message.sender_id, fallback="")
        elif hasattr(runtime.channel, "resolve"):
            discoverer_name = await runtime.channel.resolve(message.sender_id, fallback="")

    observation = await runtime.run_blocking(
        runtime.store.record_observation,
        image_bytes=image_bytes,
        source_message_id=target.message_id or message.message_id,
        chat_id=message.chat_id,
        chat_type=message.chat_type,
        sender_id=message.sender_id,
        predicted_label=prediction.label,
        confidence=prediction.confidence,
        accepted=prediction.accepted,
        discoverer_name=discoverer_name or None,
        asset_kind=target.resource_type,
    )
    if runtime.services is not None:
        runtime.services.notify_catalog_changed()

    describe_sticker_asset = runtime.helper("describe_sticker_asset")
    spawn_detached_task = runtime.helper("spawn_detached_task")
    if (
        runtime.sticker_describer is not None
        and describe_sticker_asset is not None
        and not observation.asset.description
        and (
            target.resource_type == "sticker"
            or observation.asset.label in {"nailong", "naiwa"}
        )
    ):
        coro = describe_sticker_asset(
            observation.asset,
            recognition_bytes,
            image_url=target.analysis_url,
        )
        task_name = f"sticker-description:{observation.asset.id}"
        if spawn_detached_task is not None:
            spawn_detached_task(coro, name=task_name)
        else:
            asyncio.create_task(coro, name=task_name)

    qq_chain = (
        runtime.platform == "qq"
        and message.chat_type == "group"
        and message.mentioned_bot
        and observation.asset.label in {"nailong", "naiwa"}
    )
    reply_mention_fn = runtime.helper("reply_mention_result")

    async def _reply_mention() -> None:
        if reply_mention_fn is not None:
            await reply_mention_fn(message, observation, prediction)
        else:
            await reply_mention_result(runtime, message, observation, prediction)

    if not observation.is_new_observation:
        LOGGER.info(
            "Skipping duplicate message source_message_id=%s",
            target.message_id or message.message_id,
        )
        if qq_chain:
            await continue_chain(
                runtime,
                message,
                observation,
                prediction,
                include_prediction=True,
            )
        elif message.mentioned_bot:
            await _reply_mention()
        return

    response_mode = media_response_mode(
        mentioned_bot=message.mentioned_bot,
        chat_type=message.chat_type,
        label=observation.asset.label,
    )
    if response_mode == "prediction":
        if qq_chain:
            await continue_chain(
                runtime,
                message,
                observation,
                prediction,
                include_prediction=True,
            )
        elif message.mentioned_bot:
            await _reply_mention()
        else:
            text = (
                format_prediction(prediction)
                if format_prediction is not None
                else f"识别结果：{DISPLAY_LABELS.get(prediction.label, prediction.label)}。"
            )
            await _reply_text(runtime, message, text)
    elif response_mode == "chain":
        await continue_chain(runtime, message, observation, prediction)


# ---------------------------------------------------------------------------
# 5. 新人入群欢迎与奶亲仪式
# ---------------------------------------------------------------------------


async def handle_user_added(runtime: BotRuntime, event: MembersAdded) -> None:
    """为入群新人登记奶家人并起一次奶名，含邀请人时触发奶亲仪式卡片与语音。"""
    chat_id = event.chat_id
    entries: list[tuple[str, str]] = []
    kinship_names: list[tuple[str | None, str]] = []
    claimed_ids: list[str] = []
    sent = False
    LOGGER.info(
        "Milk name welcome event received instance=%s members=%d",
        runtime.channel.scope.instance_id,
        len(event.members),
    )
    await runtime.run_blocking(runtime.store.record_chat, chat_id, "group")
    await runtime.run_blocking(
        runtime.store.record_milk_family_members,
        [(member.id, member.name) for member in event.members],
        chat_id=chat_id,
    )
    family_member_ids = runtime.helper("family_member_ids")
    if isinstance(family_member_ids, dict):
        family_member_ids.setdefault(chat_id, {}).update(
            {runtime.store.identity_hash(member.id): member.id for member in event.members}
        )
    operator_id = event.operator_id
    newcomer_ids = [member.id for member in event.members]
    kinship_ids: set[str] = set()
    # 自行入群时操作人可能就是新人。没有独立邀请人时只走常规欢迎。
    if operator_id and newcomer_ids and operator_id not in newcomer_ids:
        kinship_ids = await runtime.run_blocking(
            runtime.store.record_milk_kinships,
            chat_id,
            operator_id,
            newcomer_ids,
        )
    if not await runtime.run_blocking(runtime.store.proactive_enabled, chat_id):
        LOGGER.info(
            "Milk name welcome skipped instance=%s reason=proactive_disabled",
            runtime.channel.scope.instance_id,
        )
        return

    resolve_real_name = getattr(runtime.channel, "resolve_real_name", None)
    make_milk_name = runtime.helper("make_milk_name")
    current_milk_name_options = runtime.helper("current_milk_name_options")
    format_milk_name_welcome = runtime.helper("format_milk_name_welcome")
    format_milk_name_welcome_speech = runtime.helper("format_milk_name_welcome_speech")
    format_milk_kinship_speech = runtime.helper("format_milk_kinship_speech")
    build_milk_kinship_card = runtime.helper("build_milk_kinship_card")
    build_banner_reply_card = runtime.helper("build_banner_reply_card")

    async def lookup_real_name(user_id: str) -> str | None:
        if resolve_real_name is not None:
            try:
                return await resolve_real_name(user_id)
            except Exception:
                LOGGER.warning(
                    "Milk kinship real name lookup failed instance=%s",
                    runtime.channel.scope.instance_id,
                )
        return None

    async def _name_options() -> Any:
        if current_milk_name_options is not None:
            return await current_milk_name_options()
        return ()

    def _gen_milk_name(name: str) -> str:
        if make_milk_name is not None:
            return make_milk_name(name)
        return f"奶{name[:2]}"

    try:
        for user in event.members:
            user_id = user.id
            if not isinstance(user_id, str) or not user_id:
                continue
            claimed = await runtime.run_blocking(
                runtime.store.claim_milk_name_welcome,
                chat_id,
                user_id,
            )
            if not claimed:
                continue
            claimed_ids.append(user_id)
            display_name = user.name.strip() if isinstance(user.name, str) else ""
            if not display_name:
                # 飞书事件可能没有 name；缺通讯录权限时也欢迎新人，不静默跳过。
                try:
                    display_name = await runtime.channel.resolve(user_id, fallback="")
                except Exception:
                    LOGGER.warning(
                        "Milk name welcome name lookup failed instance=%s",
                        runtime.channel.scope.instance_id,
                    )
                display_name = display_name.strip() if isinstance(display_name, str) else ""
            name_known = bool(display_name)
            display_name = display_name or "新朋友"
            assigned = await runtime.run_blocking(
                runtime.store.assign_milk_name,
                user_id,
                original_name=display_name,
                milk_name=_gen_milk_name(display_name),
                original_name_known=name_known,
                name_options=await _name_options(),
                replace_existing=False,
            )
            entries.append((display_name, assigned.milk_name))
            if user_id in kinship_ids:
                real_name = user.real_name or await lookup_real_name(user_id)
                kinship_names.append((real_name, assigned.milk_name))

        if not entries:
            LOGGER.info(
                "Milk name welcome skipped instance=%s reason=no_new_members",
                runtime.channel.scope.instance_id,
            )
            return

        welcome_text = (
            format_milk_name_welcome(entries)
            if format_milk_name_welcome is not None
            else "欢迎 " + "、".join(f"{orig}（奶名：{milk}）" for orig, milk in entries)
        )
        welcome_content: dict[str, Any] = {"text": welcome_text}
        welcome_voice = secrets.choice(("nailong", "naiwa"))
        welcome_speech = None

        if kinship_names and operator_id:
            inviter = await runtime.run_blocking(runtime.store.milk_name_for_user, operator_id)
            inviter_real_name = await lookup_real_name(operator_id)
            if inviter is None:
                display_name = inviter_real_name or "邀请人"
                inviter = await runtime.run_blocking(
                    runtime.store.assign_milk_name,
                    operator_id,
                    original_name=display_name,
                    milk_name=_gen_milk_name(display_name),
                    original_name_known=bool(inviter_real_name),
                    name_options=await _name_options(),
                    replace_existing=False,
                )
            inviter_name = (
                f"{inviter_real_name}（奶名：{inviter.milk_name}）"
                if inviter_real_name
                else f"奶名：{inviter.milk_name}"
            )
            newcomers = "、".join(
                f"{real_name}（奶名：{milk_name}）" if real_name else f"奶名：{milk_name}"
                for real_name, milk_name in kinship_names
            )
            welcomed_kinship_ids = [user_id for user_id in claimed_ids if user_id in kinship_ids]
            dialogue = pick_milk_kinship_dialogue(chat_id, operator_id, welcomed_kinship_ids)
            nailong, naiwa = dialogue
            if format_milk_kinship_speech is not None:
                welcome_speech = format_milk_kinship_speech(
                    (inviter_real_name, inviter.milk_name),
                    kinship_names,
                    nailong if welcome_voice == "nailong" else naiwa,
                )
            milk_kinship_banner = runtime.banner("milk_kinship") or runtime.helper(
                "milk_kinship_banner"
            )
            if build_milk_kinship_card is not None and build_banner_reply_card is not None:
                welcome_content = {
                    "card": build_banner_reply_card(
                        build_milk_kinship_card(
                            inviter_name,
                            newcomers,
                            welcome_text if len(kinship_names) < len(entries) else "",
                            dialogue,
                        ),
                        mention_open_id=None,
                        banner_variant="milk-kinship",
                        collapsible=False,
                    ),
                    "card_banner": milk_kinship_banner,
                }
            welcome_text += (
                f"\n{inviter_name}和{newcomers}结奶亲啦！"
                f"\n奶龙：{nailong}"
                f"\n奶蛙：{naiwa}"
            )

        speech_text = welcome_speech or (
            format_milk_name_welcome_speech(entries, voice=welcome_voice)
            if format_milk_name_welcome_speech is not None
            else welcome_text
        )
        send_with_speech = runtime.send_text_with_optional_speech or (
            runtime.responses.send_text_with_optional_speech
            if runtime.responses is not None
            else None
        )
        if send_with_speech is not None:
            text_result, audio_result = await send_with_speech(
                ResponseBundle(
                    message_id=f"welcome:{secrets.token_hex(8)}",
                    chat_id=chat_id,
                    user_id=claimed_ids[0] if claimed_ids else "",
                    text_content=welcome_content,
                    speech_text=speech_text,
                    voice=welcome_voice,
                    audio_source="opus",
                )
            )
        else:
            text_result = await runtime.send_message(chat_id, welcome_content)
            audio_result = None

        if (
            "card" in welcome_content
            and not text_result.success
            and text_result.error
            and text_result.error.code not in {ErrorCode.TARGET_REVOKED, ErrorCode.SEND_TIMEOUT}
        ):
            # 卡片被明确拒绝时只补文字，语音已独立尝试发送。
            text_result = await runtime.send_message(chat_id, {"text": welcome_text})
        sent = text_result.success
        if not sent:
            LOGGER.error(
                "Milk name welcome failed instance=%s members=%d error_code=%s",
                runtime.channel.scope.instance_id,
                len(entries),
                getattr(text_result.error, "code", None),
            )
            return
        LOGGER.info(
            "Milk name welcome sent instance=%s members=%d voice_sent=%s",
            runtime.channel.scope.instance_id,
            len(entries),
            bool(audio_result and audio_result.success),
        )
    except Exception:
        LOGGER.error(
            "Milk name welcome handling failed instance=%s members=%d",
            runtime.channel.scope.instance_id,
            len(entries),
        )
    finally:
        # 只释放当前处理者占用的新人，不触碰以前成功欢迎过的人。
        if not sent:
            for user_id in claimed_ids:
                await runtime.run_blocking(
                    runtime.store.release_milk_name_welcome,
                    chat_id,
                    user_id,
                )


# ---------------------------------------------------------------------------
# 6. 群初始化（登记成员 + 历史表情收录）
# ---------------------------------------------------------------------------


async def initialize_group(runtime: BotRuntime, chat_id: str) -> None:
    """手动登记全群成员，并识别最近历史消息里的表情包。"""
    await runtime.run_blocking(runtime.store.record_chat, chat_id, "group")
    try:
        members = await runtime.channel.get_chat_members(chat_id)
        await runtime.run_blocking(
            runtime.store.record_milk_family_members,
            [(member.id, member.name) for member in members],
            chat_id=chat_id,
        )
    except Exception:
        LOGGER.warning(
            "New group member enrollment failed instance=%s",
            runtime.channel.scope.instance_id,
            exc_info=True,
        )

    download_fn = runtime.helper("download_target") or runtime.channel.download_target
    doubao_detector = runtime.helper("doubao_detector")
    inference_dispatcher = runtime.helper("inference_dispatcher")

    try:
        stickers = await runtime.channel.get_recent_stickers(chat_id)
        for sticker in stickers:
            try:
                image_bytes = await download_fn(
                    ImageTarget(
                        sticker.message_id,
                        sticker.file_key,
                        "sticker",
                        "resolved",
                    )
                )
                if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
                    continue
                recognition_bytes = await runtime.run_blocking(
                    gif_recognition_frame,
                    image_bytes,
                )
                if doubao_detector and inference_dispatcher is not None:
                    guard = await inference_dispatcher.detect_doubao_bytes(
                        recognition_bytes,
                        message_id=f"{sticker.message_id}:guard",
                        chat_id=chat_id,
                        user_id=sticker.sender_id,
                    )
                    if guard.detected:
                        continue
                prediction = await inference_dispatcher.predict_bytes(
                    recognition_bytes,
                    message_id=sticker.message_id,
                    chat_id=chat_id,
                    user_id=sticker.sender_id,
                )
                if not prediction.accepted or prediction.label not in {"nailong", "naiwa"}:
                    continue
                observation = await runtime.run_blocking(
                    runtime.store.record_observation,
                    image_bytes=image_bytes,
                    source_message_id=sticker.message_id,
                    chat_id=chat_id,
                    chat_type="group",
                    sender_id=sticker.sender_id,
                    predicted_label=prediction.label,
                    confidence=prediction.confidence,
                    accepted=True,
                    promote_seed=True,
                    asset_kind="sticker",
                )
                if observation.is_new_asset and runtime.services is not None:
                    runtime.services.notify_catalog_changed()
            except Exception:
                LOGGER.warning(
                    "Historical sticker analysis failed instance=%s",
                    runtime.channel.scope.instance_id,
                    exc_info=True,
                )
    except Exception:
        LOGGER.warning(
            "New group history initialization failed instance=%s",
            runtime.channel.scope.instance_id,
            exc_info=True,
        )

    send_milk_name_speech = runtime.helper("send_milk_name_speech")
    if send_milk_name_speech is not None:
        await send_milk_name_speech(chat_id, "我进来了！")


__all__ = [
    "DISPLAY_LABELS",
    "MAX_IMAGE_BYTES",
    "continue_chain",
    "format_chain_caption",
    "gif_recognition_frame",
    "handle_media_message",
    "handle_user_added",
    "import_social_link",
    "initialize_group",
    "media_response_mode",
    "reply_mention_result",
    "send_milk_image",
    "should_reply_media_error",
    "transcode_fallback_image",
]
