"""奶图配音 Mod：给回复/附带的图片或随机奶图看图现编台词并配对应角色语音。"""

from __future__ import annotations

import io
import logging
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from PIL import Image

from ...domain.milk_family import build_sticker_dub_line
from ..context import MessageContext
from ..dispatch import ResponseBundle
from ..features.base import Workload
from ..features.sticker_dub import StickerDubRequest, _parse_dub_request
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

_VOICE_TITLES: dict[str, str] = {
    "nailong": "奶龙配音",
    "naiwa": "奶蛙配音",
    "nainiang": "奶娘配音",
}


def _raw_parent_id(message: Any) -> str | None:
    if message is None:
        return None
    raw_value = getattr(message, "raw", None)
    raw = raw_value if isinstance(raw_value, dict) else {}
    nested = raw.get("message")
    if isinstance(nested, dict) and nested.get("parent_id"):
        return str(nested["parent_id"])
    parent_id = raw.get("parent_id")
    return parent_id if isinstance(parent_id, str) and parent_id else None


def _default_gif_recognition_frame(image_bytes: bytes) -> bytes:
    """GIF 取中间帧用于识别/看图，静图直接原样返回。"""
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


def _is_speech_error(error: BaseException, runtime: BotRuntime) -> bool:
    err_cls = runtime.helper("speech_error_type")
    if isinstance(err_cls, type) and isinstance(error, err_cls):
        return True
    return type(error).__name__ == "SpeechError"


def _admit_speech(runtime: BotRuntime, context: MessageContext) -> Any:
    limiter = (
        getattr(runtime.services, "speech_limiter", None)
        if runtime.services is not None
        else None
    )
    if limiter is None:
        return nullcontext()
    return limiter.admit(chat_id=context.chat_id, user_id=context.sender_id)


class StickerDubMod(BaseBotMod):
    """回复或附带奶图时，用对应角色音色看图配音。"""

    spec = ModSpec(
        mod_id="sticker_dub",
        name="奶图配音",
        category="语音",
        priority=9_940,
        workload=Workload.BACKGROUND,
        help_entries=(
            ModHelpEntry(
                command="奶图配音 / 回复图片 配音",
                description="随机发一张奶图并配对应角色语音（也可回复指定图片配音，或指定奶龙配音/奶蛙配音/奶娘配音）。",
                examples=("奶图配音", "奶龙配音", "奶蛙配音"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "奶图配音",
                "看图配音",
                "配音",
                "奶龙配音",
                "奶蛙配音",
                "奶娘配音",
                "给这张图配音",
            ),
            description="给回复的图片或随机奶图看图现编搞笑口语台词并配对应角色语音",
            example="奶图配音",
        ),
    )

    def _request_for(self, context: MessageContext) -> StickerDubRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return _parse_dub_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self._build_plan(context, request, runtime)

    async def _build_plan(
        self,
        context: MessageContext,
        request: StickerDubRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = context.metadata.get("legacy_message")
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        resources = getattr(message, "resources", None) or context.resources
        has_inline_image = any(
            getattr(resource, "type", None) in {"image", "sticker"} for resource in resources
        )
        is_external_platform = runtime.platform != "feishu"
        reply_options = {"reply_to": context.message_id}

        gif_frame_fn = runtime.helper("gif_recognition_frame") or _default_gif_recognition_frame
        describe_historical = runtime.helper("describe_historical_sticker_asset")
        inference_dispatcher = runtime.helper("inference_dispatcher")

        async def run_dub() -> ResponsePlan | None:
            label: str | None = None
            description: str | None = None
            random_asset: Any = None
            dub_image_bytes: bytes | None = None
            dub_image_url: str | None = None
            allow_shared_cdn = False

            asset = (
                await runtime.run_blocking(
                    runtime.store.asset_for_reference,
                    reference_id,
                    external_only=is_external_platform,
                )
                if reference_id and runtime.store is not None
                else None
            )
            if asset is not None:
                label = asset.label
                description = asset.description
                allow_shared_cdn = True
                try:
                    raw_bytes = await runtime.run_blocking(asset.path.read_bytes)
                    dub_image_bytes = await runtime.run_blocking(gif_frame_fn, raw_bytes)
                except Exception:
                    dub_image_bytes = None
                if (
                    not description
                    and runtime.sticker_describer is not None
                    and dub_image_bytes
                    and callable(describe_historical)
                ):
                    try:
                        description = await describe_historical(asset, dub_image_bytes)
                    except Exception:
                        LOGGER.debug("Sticker dub description lookup skipped asset_id=%s", asset.id)
            elif (reference_id or has_inline_image) and message is not None:
                target = await self._resolve_image_target(runtime, message)
                if target is not None and getattr(target, "file_key", None):
                    image_bytes = await self._download_target(runtime, target)
                    if image_bytes:
                        rec_bytes = await runtime.run_blocking(gif_frame_fn, image_bytes)
                        dub_image_bytes = rec_bytes
                        dub_image_url = getattr(target, "analysis_url", None)
                        if inference_dispatcher is not None:
                            try:
                                prediction = await inference_dispatcher.predict_bytes(
                                    rec_bytes,
                                    message_id=context.message_id,
                                    chat_id=context.chat_id,
                                    user_id=context.sender_id,
                                )
                                label = prediction.label if prediction.accepted else "other"
                            except Exception:
                                label = "nailong"
                        else:
                            label = "nailong"

            if label is None:
                preferred_label = (
                    request.voice_override
                    if request.voice_override in {"nailong", "naiwa"}
                    else None
                )
                random_asset = (
                    await runtime.run_blocking(
                        runtime.store.random_milk_asset,
                        label=preferred_label,
                        prefer_described=True,
                        external_only=is_external_platform,
                    )
                    if runtime.store is not None
                    else None
                )
                if random_asset is None:
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={
                                    "text": "图库里还没有可用的奶图，先发几张奶龙或奶蛙图吧！"
                                },
                                options=reply_options,
                            ),
                        ),
                        handled=True,
                    )
                label = random_asset.label
                description = random_asset.description
                allow_shared_cdn = True
                try:
                    raw_bytes = await runtime.run_blocking(random_asset.path.read_bytes)
                    dub_image_bytes = await runtime.run_blocking(gif_frame_fn, raw_bytes)
                except Exception:
                    dub_image_bytes = None

            voice = request.voice_override or ("naiwa" if label == "naiwa" else "nailong")
            voice_title = _VOICE_TITLES[voice]
            spoken_text: str | None = None
            if runtime.sticker_describer is not None and dub_image_bytes is not None:
                dub_asset_id = (
                    asset.id
                    if asset is not None
                    else (random_asset.id if random_asset is not None else None)
                )
                cdn_url: str | None = dub_image_url
                if runtime.resolve_analysis_image_url is not None:
                    cdn_url = await runtime.resolve_analysis_image_url(
                        dub_image_bytes,
                        existing_url=dub_image_url,
                        asset_id=dub_asset_id,
                        allow_shared_feishu=allow_shared_cdn,
                    )
                if cdn_url or not runtime.sticker_describer.requires_feishu_cdn:
                    spoken_text = await runtime.sticker_describer.generate_dub_line(
                        dub_image_bytes,
                        voice=voice,
                        image_url=cdn_url,
                    )
            if not spoken_text:
                spoken_text = build_sticker_dub_line(
                    label=label,
                    description=description,
                    voice=voice,
                )
            display_text = f"🎙️ {voice_title}：「{spoken_text}」"
            if (
                random_asset is not None
                and runtime.send_milk_image is not None
                and message is not None
            ):
                await runtime.send_milk_image(
                    message,
                    random_asset,
                    hdr_probability=0.0,
                    reply_to=True,
                )
            if runtime.speech_dispatcher is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": display_text},
                            options=reply_options,
                        ),
                    ),
                    handled=True,
                )
            send_with_speech = runtime.send_text_with_optional_speech
            if send_with_speech is None and runtime.responses is not None:
                send_with_speech = runtime.responses.send_text_with_optional_speech
            if send_with_speech is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": display_text},
                            options=reply_options,
                        ),
                    ),
                    handled=True,
                )
            try:
                with _admit_speech(runtime, context):
                    text_result, audio_result = await send_with_speech(
                        ResponseBundle(
                            message_id=context.message_id,
                            chat_id=context.chat_id,
                            user_id=context.sender_id,
                            text_content={"text": display_text},
                            speech_text=spoken_text,
                            voice=voice,
                            audio_source="wav" if context.platform == "qq" else "opus",
                            options=reply_options,
                        )
                    )
                if text_result.success and (audio_result is None or audio_result.success):
                    return None
            except Exception as error:
                if not _is_speech_error(error, runtime):
                    LOGGER.exception("Sticker dub speech failed")
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": display_text},
                        options=reply_options,
                    ),
                ),
                handled=True,
            )

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name="sticker_dub",
                    lane="background",
                    run=run_dub,
                    fallback_messages=(
                        MessageAction(
                            content={"text": "配音队列有点忙，稍后再试一次吧。"},
                            options=reply_options,
                        ),
                    ),
                ),
            ),
            handled=True,
        )

    async def _resolve_image_target(self, runtime: BotRuntime, message: Any) -> Any:
        if runtime.resolve_target_image is not None:
            return await runtime.resolve_target_image(message)
        if runtime.channel is not None and hasattr(runtime.channel, "resolve_image_target"):
            return await runtime.channel.resolve_image_target(message)
        return None

    async def _download_target(self, runtime: BotRuntime, target: Any) -> bytes | None:
        download_fn = runtime.helper("download_target")
        if callable(download_fn):
            return await download_fn(target)
        if runtime.channel is not None and hasattr(runtime.channel, "download_target"):
            return await runtime.channel.download_target(target)
        return None
