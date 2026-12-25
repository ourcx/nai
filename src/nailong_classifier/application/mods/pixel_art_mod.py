"""像素奶图 Mod：将回复/附带的图片或随机奶图转换为飞书彩色像素画卡片或文本字符画。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ...imaging.pixel_card import DEFAULT_PIXEL_WIDTH, build_pixel_art_card
from ..context import MessageContext
from ..features.base import Workload
from ..features.pixel_art import PixelArtRequest, parse_pixel_art_request
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)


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


class PixelArtMod(BaseBotMod):
    """将回复/附带的图片或随机奶图转换为彩色像素画卡片。"""

    spec = ModSpec(
        mod_id="pixel_art",
        name="像素奶图",
        category="创作",
        priority=9_935,
        workload=Workload.BACKGROUND,
        help_entries=(
            ModHelpEntry(
                command="像素奶图 / 回复图片 像素化",
                description=(
                    "把回复的图片或随机奶图转成彩色像素字符消息"
                    "（可加列数，如「像素化 24」）。"
                ),
                examples=("像素奶图", "像素化 24", "像素奶龙"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("像素奶图", "像素化", "像素画", "像素奶龙", "像素奶蛙", "字符画"),
            description="把回复的图片或随机奶图转换成彩色像素字符画卡片",
            example="像素奶图",
        ),
    )

    def _request_for(self, context: MessageContext) -> PixelArtRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return parse_pixel_art_request(context.text)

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
        request: PixelArtRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = context.metadata.get("legacy_message")
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        resources = getattr(message, "resources", None) or context.resources
        has_inline_image = any(
            getattr(resource, "type", None) in {"image", "sticker"} for resource in resources
        )
        is_external_platform = runtime.platform != "feishu"
        options = {"reply_to": context.message_id}

        async def run_pixel_art() -> ResponsePlan | None:
            image_bytes: bytes | None = None
            source_caption = "像素奶图"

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
                try:
                    image_bytes = await runtime.run_blocking(asset.path.read_bytes)
                    role_name = {"nailong": "奶龙", "naiwa": "奶蛙"}.get(asset.label, "奶图")
                    source_caption = f"像素{role_name}"
                except OSError:
                    LOGGER.warning("Pixel art asset missing path=%s", asset.path)
            elif reference_id or has_inline_image:
                target = await self._resolve_image_target(runtime, message)
                if target is not None and getattr(target, "file_key", None):
                    image_bytes = await self._download_target(runtime, target)
                if not image_bytes:
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={
                                    "text": "没能读取到原图，请回复一张图片或直接带图再试一次。"
                                },
                                options=options,
                            ),
                        ),
                        handled=True,
                    )
            else:
                random_asset = (
                    await runtime.run_blocking(
                        runtime.store.random_milk_asset,
                        label=request.label_override,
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
                                options=options,
                            ),
                        ),
                        handled=True,
                    )
                try:
                    image_bytes = await runtime.run_blocking(random_asset.path.read_bytes)
                    role_name = {"nailong": "奶龙", "naiwa": "奶蛙"}.get(random_asset.label, "奶图")
                    source_caption = f"像素{role_name}"
                except OSError:
                    LOGGER.warning("Pixel art random asset missing path=%s", random_asset.path)

            if not image_bytes:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "读取图片失败了，换一张图试试吧。"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )

            try:
                result = await runtime.run_blocking(
                    build_pixel_art_card,
                    image_bytes,
                    width=request.width or DEFAULT_PIXEL_WIDTH,
                    caption=source_caption,
                )
            except Exception:
                LOGGER.exception("Failed to render pixel art card")
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "这张图片暂时无法转换成像素画，换一张图试试吧。"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )

            if context.platform == "feishu":
                content: dict[str, Any] = {
                    "card": result.card,
                    "fallback_text": result.fallback_text,
                }
            else:
                content = {"text": result.fallback_text}
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name="pixel_art",
                    lane="background",
                    run=run_pixel_art,
                    fallback_messages=(
                        MessageAction(
                            content={"text": "像素画队列有点忙，稍后再试一次吧。"},
                            options=options,
                        ),
                    ),
                ),
            ),
            handled=True,
        )

    async def _resolve_image_target(self, runtime: BotRuntime, message: Any) -> Any:
        if message is None:
            return None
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
