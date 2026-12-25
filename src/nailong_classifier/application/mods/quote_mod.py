"""语录与梗百科 Mod：随机语录、查梗、热梗排行与刷新梗库。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..context import MessageContext
from ..features.base import Workload
from ..features.quotes import QuoteRequest, parse_quote_request
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)


def _quote_source_label(source: str) -> str:
    return {
        "naiva-abstract": "语录档案",
        "public-abstract": "公开语料蒸馏",
        "gengwiki": "梗Wiki",
        "cnmeme-remix": "梗大全二创",
    }.get(source, "语录档案")


def quote_attribution(*, source: str, speaker: str) -> str | None:
    """梗大全二创的虚构发言人只是生成素材，不作为署名展示。"""
    if source == "cnmeme-remix":
        return None
    return f"{speaker} · {_quote_source_label(source)}"


def _is_meme_knowledge_error(exc: BaseException) -> bool:
    return any(cls.__name__ == "MemeKnowledgeError" for cls in type(exc).__mro__)


class QuoteMod(BaseBotMod):
    """语录与梗百科 Mod：抽取随机语录、查询梗百科、查看热梗与刷新梗库。"""

    spec = ModSpec(
        mod_id="quotes",
        name="语录与梗百科",
        category="奶签",
        priority=9_840,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="语录 / 语录 关键词",
                description="从语录档案或梗Wiki人物语录中随机抽取一条语录。",
                examples=("语录", "语录 奶龙"),
            ),
            ModHelpEntry(
                command="查梗 关键词 / 热梗 / 刷新梗库",
                description="查询本地梗百科缓存（未命中时自动检索公开百科），或查看热梗排行与刷新梗库。",
                examples=("查梗 奶龙", "热梗", "刷新梗库"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "语录",
                "随机语录",
                "来句语录",
                "抽象语录",
                "查梗",
                "梗百科",
                "什么梗",
                "热梗",
                "热门梗",
                "刷新梗库",
            ),
            description="随机抽取语录、查询网络热梗解释、查看热梗排行或刷新本地梗库",
            example="语录",
        ),
    )

    def _request_for(self, context: MessageContext) -> QuoteRequest | None:
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_quote_request(context.text)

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
        return await self._handle_request(context, request, runtime)

    async def _handle_request(
        self,
        context: MessageContext,
        request: QuoteRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        if request.action == "quote":
            record = await runtime.run_blocking(runtime.store.random_quote, request.query)
            if record is None:
                text = "语录档案还是空的，先刷新梗库或补充内置语录。"
            else:
                attribution = quote_attribution(
                    source=record.source,
                    speaker=record.speaker,
                )
                text = record.text
                if attribution:
                    text += f"\n\n{attribution}"
            return ResponsePlan(
                messages=(MessageAction(content={"text": text}, options=options),),
                handled=True,
            )

        if request.action == "refresh":
            meme_knowledge = runtime.meme_knowledge
            if meme_knowledge is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "梗百科同步已关闭。"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )

            async def refresh() -> ResponsePlan:
                try:
                    await runtime.run_blocking(meme_knowledge.refresh)
                    result = await runtime.run_blocking(meme_knowledge.sync, runtime.store)
                    text = f"梗库已更新：{result.memes} 个梗词条，{result.quotes} 句人物语录。"
                except Exception as exc:
                    if not _is_meme_knowledge_error(exc):
                        raise
                    LOGGER.warning("Meme knowledge refresh failed", exc_info=True)
                    text = "梗库刷新失败，继续使用本地缓存。"
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                )

            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": "正在刷新梗百科本地缓存。"},
                        options=options,
                    ),
                ),
                tasks=(
                    AsyncTask(
                        name="meme_knowledge_refresh",
                        lane="background",
                        run=refresh,
                    ),
                ),
                handled=True,
            )

        meme_knowledge = runtime.meme_knowledge
        if request.action == "meme" and meme_knowledge is not None:
            try:
                await runtime.run_blocking(meme_knowledge.lookup, runtime.store, request.query)
            except Exception as exc:
                if not _is_meme_knowledge_error(exc):
                    raise
                LOGGER.warning("Remote meme lookup failed; using local cache", exc_info=True)

        query = request.query if request.action == "meme" else ""
        records = await runtime.run_blocking(runtime.store.search_memes, query, limit=10)
        if not records:
            text = "本地梗库里没有找到相关条目。"
        elif request.action == "trending":
            text = "最近收录的热梗\n" + "\n".join(
                f"{index}. {record.title}"
                for index, record in enumerate(records, 1)
            )
        else:
            record = records[0]
            parts = [record.title, record.summary]
            if record.usage_scenario:
                parts.append(f"适用语境：{record.usage_scenario}")
            if record.source_url:
                parts.append(record.source_url)
            text = "\n".join(parts)
        return ResponsePlan(
            messages=(MessageAction(content={"text": text}, options=options),),
            handled=True,
        )
