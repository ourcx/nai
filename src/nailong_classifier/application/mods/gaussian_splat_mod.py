"""伪 3D 高斯泼溅 Mod：将回复/附带的图片或随机奶图渲染为伪 3D 高斯泼溅动图或静态 3D 预览。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ...imaging.gaussian_splat import render_gaussian_splat_frame, render_gaussian_splat_gif
from ..context import MessageContext
from ..features.base import Workload
from ..features.gaussian_splat import GaussianSplatRequest, parse_gaussian_splat_request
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


class GaussianSplatMod(BaseBotMod):
    """将回复/附带的图片或随机奶图转换为伪 3D 高斯泼溅动图（飞书 GIF / QQ 静态 3D 预览）。"""

    spec = ModSpec(
        mod_id="gaussian_splat",
        name="伪 3D 高斯泼溅",
        category="创作",
        priority=9_934,
        workload=Workload.BACKGROUND,
        help_entries=(
            ModHelpEntry(
                command="高斯泼溅 / 回复图片 伪3d / 高斯点云",
                description=(
                    "把回复的图片或随机奶图转成伪 3D 高斯泼溅效果"
                    "（默认保留完整表情并叠加粒子光晕，加「点云」生成纯点云版）。"
                ),
                examples=("高斯泼溅", "高斯点云", "伪3d奶龙"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("高斯泼溅", "高斯点云", "伪3d", "3d化", "点云化", "高斯奶龙", "高斯奶蛙"),
            description="把回复的图片或随机奶图渲染成伪 3D 高斯泼溅动图或高斯点云图",
            example="高斯泼溅",
        ),
    )

    def _request_for(self, context: MessageContext) -> GaussianSplatRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return parse_gaussian_splat_request(context.text)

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
        request: GaussianSplatRequest,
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

        async def run_gaussian_splat() -> ResponsePlan | None:
            image_bytes: bytes | None = None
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
                except OSError:
                    LOGGER.warning("Gaussian splat asset missing path=%s", asset.path)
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
                except OSError:
                    LOGGER.warning(
                        "Gaussian splat random asset missing path=%s",
                        random_asset.path,
                    )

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
                if context.platform == "qq":
                    rendered = await runtime.run_blocking(
                        render_gaussian_splat_frame,
                        image_bytes,
                        style=request.style,
                    )
                    style_label = "高斯点云" if request.style == "point-cloud" else "伪 3D 高斯泼溅"
                    content: dict[str, Any] = {
                        "image": {"source": rendered},
                        "caption": f"{style_label}（QQ 返回静态 3D 预览）",
                    }
                else:
                    rendered = await runtime.run_blocking(
                        render_gaussian_splat_gif,
                        image_bytes,
                        style=request.style,
                    )
                    content = {"image": {"source": rendered}}
            except Exception:
                LOGGER.exception("Failed to render gaussian splat")
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    "这张图片暂时无法生成伪 3D 高斯泼溅，"
                                    "换一张清晰一点的图试试吧。"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )

            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name="gaussian_splat",
                    lane="background",
                    run=run_gaussian_splat,
                    fallback_messages=(
                        MessageAction(
                            content={"text": "伪 3D 高斯泼溅队列有点忙，稍后再试一次吧。"},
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
