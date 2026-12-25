"""表情库与找图 Mod：语义搜图、换一张、收藏重发、描述查看/标注与批量补全。"""

from __future__ import annotations

import io
import logging
from typing import TYPE_CHECKING, Any

from PIL import Image

from ..context import MessageContext
from ..features.base import Workload
from ..features.stickers import SEARCH_ACTIONS, StickerRequest, parse_sticker_request
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

MANAGE_BOARD_TEXT = (
    "表情标注台\n"
    "Web 图库：http://10.36.7.51:8765/\n"
    "多维表格：https://bytedance.larkoffice.com/base/"
    "VgPRbhVwvabSZnsEPX7cEj4Cnrg"
)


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
    """GIF 取中间帧用于视觉描述，静图原样返回。"""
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


class StickerMod(BaseBotMod):
    """表情搜索、收藏管理、人工标注、描述补全与标注台入口。"""

    spec = ModSpec(
        mod_id="stickers",
        name="表情库与找图",
        category="表情",
        priority=9_850,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="找图 一只很无语的奶蛙 / 换一张 / 更阴阳怪气一点",
                description="按角色、情绪和场景搜索最贴合的奶图；15 分钟内可继续换一张或调整语气。",
                examples=("找图 一只很无语的奶蛙", "换一张", "更阴阳怪气一点"),
            ),
            ModHelpEntry(
                command="收藏这张 / 我的表情 / 发表情 12 / 不贴切 / 取消收藏 12",
                description="收藏最近的找图结果或回复的图片，按编号重发、排除不贴切结果或移除收藏。",
                examples=("收藏这张", "我的表情", "发表情 12"),
            ),
            ModHelpEntry(
                command="表情信息 / 标注表情 描述 / 补全表情描述 / 表情标注台",
                description=(
                    "查看或人工修改图片描述，批量补齐旧图库描述，"
                    "或打开 Web 图库与多维表格审核台。"
                ),
                examples=("表情信息", "标注表情 一只奶蛙翻白眼", "表情标注台"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "找图",
                "找表情",
                "表情包",
                "换一张",
                "收藏这张",
                "我的表情",
                "发表情",
                "表情信息",
                "标注表情",
                "补全表情描述",
                "表情标注台",
            ),
            description="按角色、情绪和场景搜表情包、换一张、收藏与重发表情、查看/标注/补全表情描述",
            example="找图 一只很无语的奶蛙",
        ),
    )

    def _request_for(self, context: MessageContext) -> StickerRequest | None:
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_sticker_request(context.text)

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
        request: StickerRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}

        if request.action in SEARCH_ACTIONS:
            if runtime.sticker_search is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "表情搜索服务暂未启用。"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            return runtime.sticker_search.plan(context, request)

        message = context.metadata.get("legacy_message")
        is_external_platform = runtime.platform != "feishu"

        if request.action == "manage":
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": MANAGE_BOARD_TEXT},
                        options=options,
                    ),
                ),
                handled=True,
            )

        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        if request.action in {"label", "info"}:
            if not reference_id:
                text = (
                    "请回复一张已经收录的图片，再发送“标注表情 描述”。"
                    if request.action == "label"
                    else "请回复一张已经收录的图片，再发送“表情信息”。"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )
            asset = (
                await runtime.run_blocking(
                    runtime.store.asset_for_reference,
                    reference_id,
                    external_only=is_external_platform,
                )
                if runtime.store is not None
                else None
            )
            if asset is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "没有找到这张图，请先把它发给机器人完成收录。"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if request.action == "label":
                if not request.text:
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={"text": "用法：回复图片后发送“标注表情 一只奶蛙翻白眼”。"},
                                options=options,
                            ),
                        ),
                        handled=True,
                    )
                asset = await runtime.run_blocking(
                    runtime.store.set_asset_description,
                    asset.id,
                    request.text,
                    source="manual",
                )
                text = f"已更新图鉴 #{asset.id:04d}：{asset.description}"
            else:
                text = (
                    f"图鉴 #{asset.id:04d}\n"
                    f"{asset.description or '这张表情还没有描述。'}"
                )
            return ResponsePlan(
                messages=(MessageAction(content={"text": text}, options=options),),
                handled=True,
            )

        if runtime.sticker_describer is None:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": "表情描述服务已关闭，暂时不能自动补全。"},
                        options=options,
                    ),
                ),
                handled=True,
            )

        gif_frame_fn = runtime.helper("gif_recognition_frame") or _default_gif_recognition_frame
        describe_historical = runtime.helper("describe_historical_sticker_asset")

        async def backfill() -> ResponsePlan:
            assets = (
                await runtime.run_blocking(runtime.store.unannotated_assets, limit=20)
                if runtime.store is not None
                else []
            )
            completed: list[int] = []
            for asset in assets:
                try:
                    image_bytes = await runtime.run_blocking(asset.path.read_bytes)
                    recognition_bytes = await runtime.run_blocking(gif_frame_fn, image_bytes)
                    if callable(describe_historical) and await describe_historical(
                        asset, recognition_bytes
                    ):
                        completed.append(asset.id)
                except OSError:
                    LOGGER.warning(
                        "Sticker backfill image could not be read asset_id=%s",
                        asset.id,
                        exc_info=True,
                    )
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": f"本次补全了 {len(completed)} 张表情，语录档案已更新。"},
                        options=options,
                    ),
                )
            )

        return ResponsePlan(
            messages=(
                MessageAction(
                    content={"text": "开始补全表情描述，本次最多处理 20 张。"},
                    options=options,
                ),
            ),
            tasks=(
                AsyncTask(
                    name="sticker_description_backfill",
                    lane="background",
                    run=backfill,
                ),
            ),
            handled=True,
        )
