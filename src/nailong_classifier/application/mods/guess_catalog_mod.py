"""经典统计、图鉴与猜图榜单 Mod 套件：今日含奶量、奶龙图鉴、盲盒猜图、奶龙猎人榜。"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from ...imaging.puzzle import try_make_puzzle_image
from ..context import MessageContext
from ..features.base import Workload
from ..response import ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

DISPLAY_LABELS = {
    "nailong": "奶龙",
    "naiwa": "奶蛙",
    "other": "其他",
}
GUESS_ANSWER_LABELS = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "其他": "other",
}
_GUESS_ANSWER_PATTERN = re.compile(r"^(?:猜|是|答案是?)?\s*(奶龙|奶蛙|其他)$")


# ---- Pure helpers, parsers & formatters ----


def _message_or_context(context: MessageContext) -> Any:
    return context.metadata.get("legacy_message") or context


def is_daily_stats_command(text: str) -> bool:
    return text.strip() in {"今日含奶量", "含奶量"}


def is_catalog_command(text: str) -> bool:
    return text.strip() in {"奶龙图鉴", "查看奶龙图鉴", "打开奶龙图鉴"}


def is_guess_start_command(text: str) -> bool:
    return text.strip() in {"猜图", "盲盒猜图", "来一局", "猜一猜"}


def is_guess_reveal_command(text: str) -> bool:
    return text.strip() in {"公布答案", "揭晓答案", "公布"}


def is_guess_ranking_command(text: str) -> bool:
    return text.strip() in {"猜图榜", "猜图排行榜", "猜图积分榜"}


def is_hunter_ranking_command(text: str) -> bool:
    return text.strip() in {"奶龙猎人榜", "猎人榜", "奶图猎人榜"}


def parse_guess_answer(text: str) -> str | None:
    """把「奶龙」「猜奶蛙」「是奶龙」这类抢答解析成内部标签，其它文本返回 None。"""
    match = _GUESS_ANSWER_PATTERN.fullmatch(text.strip())
    return GUESS_ANSWER_LABELS[match.group(1)] if match else None


def _allow_mentioned_guess_answer(context: MessageContext) -> bool:
    if "guess_answers_with_mention" in context.metadata:
        return bool(context.metadata["guess_answers_with_mention"])
    return context.platform in {"qq", "onebot"}


def format_daily_stats(stats: Any) -> str:
    return (
        f"今日含奶量：{stats.milk_percent}%\n"
        f"奶龙 {stats.nailong} · 奶蛙 {stats.naiwa} · 其他 {stats.other}\n"
        f"今日共识别 {stats.total} 张图片/表情，新收录奶龙 {stats.new_nailong} 张。"
    )


def format_catalog_caption(stats: Any, shown: int) -> str:
    return (
        f"共收录 {stats.total} 张：奶龙 {stats.nailong} · 奶蛙 {stats.naiwa}。"
        f"今日新增 {stats.today_new} 张，"
        f"当前展示最近 {shown} 张。"
    )


def format_guess_prompt(*, mentioned_answers: bool = False) -> str:
    answer_instruction = "@我后发" if mentioned_answers else "直接发"
    return (
        "🎲 盲盒猜图开始！\n"
        "这是打了码的局部，猜猜它是奶龙、奶蛙还是其他？"
        f"{answer_instruction}「奶龙」「奶蛙」或「其他」抢答，首答对者得 1 分。"
    )


def format_guess_correct(result: Any, display_name: str) -> str:
    answer = DISPLAY_LABELS.get(result.answer, result.answer)
    return f"🎉 {display_name} 抢答正确！答案是{answer}，积 1 分。发「猜图」再来一局。"


def format_guess_wrong() -> str:
    return "答错了，再想想～（答案保密，让别人也猜猜）"


def format_guess_already_settled() -> str:
    return "这一局已经被抢答啦，发「猜图」开新的一局。"


def format_guess_no_assets() -> str:
    return "图鉴里还没有可用的奶图，先让大家多发几张再来玩吧。"


def format_guess_reveal(round_: Any) -> str:
    answer = DISPLAY_LABELS.get(round_.answer, round_.answer)
    return f"本局答案揭晓：这是{answer}（图鉴 #{round_.asset.id:04d}）。发「猜图」开新的一局。"


def format_guess_no_open_round() -> str:
    return "现在没有进行中的猜图，发「猜图」开一局吧。"


def format_guess_ranking(rankings: list[Any]) -> str:
    if not rankings:
        return "还没有人上榜，发「猜图」开一局，抢答得分。"
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 猜图积分榜"]
    for index, ranking in enumerate(rankings):
        prefix = medals[index] if index < len(medals) else f"{index + 1}."
        lines.append(f"{prefix} {ranking.display_name}：{ranking.score} 分")
    return "\n".join(lines)


def format_hunter_ranking(rankings: list[Any]) -> str:
    if not rankings:
        return "还没有人上榜。发奶龙或奶蛙图被收进图鉴，就能成为首发猎人。"
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏹 奶龙猎人榜（首发入典数）"]
    for index, ranking in enumerate(rankings):
        prefix = medals[index] if index < len(medals) else f"{index + 1}."
        lines.append(f"{prefix} {ranking.display_name}：{ranking.discovered} 张")
    return "\n".join(lines)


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


async def _is_asset_allowed(runtime: BotRuntime, asset: Any) -> bool:
    helper = runtime.helper("is_asset_allowed_for_channel")
    if callable(helper):
        return bool(await helper(asset))
    return True


def _fallback_daily_stats_card(stats: Any, fallback_text: str) -> dict[str, Any]:
    return {
        "schema": "2.0",
        "config": {
            "summary": {
                "content": f"今日含奶量 {stats.milk_percent}%，共识别 {stats.total} 张"
            }
        },
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "今日含奶量"},
        },
        "body": {"elements": [{"tag": "markdown", "content": fallback_text}]},
    }


# ---- Mods ----


class DailyStatsMod(BaseBotMod):
    """今日含奶量统计 Mod。"""

    spec = ModSpec(
        mod_id="daily_stats",
        name="今日含奶量",
        category="设置",
        priority=8_700,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="今日含奶量 / 含奶量",
                description="查看本群今日识别的奶龙、奶蛙、其他图片数量与含奶量占比。",
                examples=("今日含奶量", "含奶量"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("今日含奶量", "含奶量", "今日统计", "奶量日报"),
            description="查询本群今日识图总数、奶龙/奶蛙分布与含奶量百分比",
            example="今日含奶量",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return is_daily_stats_command(context.text)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        stats = await runtime.run_blocking(runtime.store.daily_stats, context.chat_id)
        fallback_text = format_daily_stats(stats)
        build_card = runtime.helper("build_daily_stats_card")
        card = (
            build_card(stats)
            if callable(build_card)
            else _fallback_daily_stats_card(stats, fallback_text)
        )
        await _reply_card(runtime, message, card, fallback_text)
        return ResponsePlan(handled=True)


class CatalogMod(BaseBotMod):
    """奶龙图鉴展示 Mod。"""

    spec = ModSpec(
        mod_id="catalog",
        name="奶龙图鉴",
        category="识图",
        priority=8_600,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶龙图鉴",
                description="查看最近收录的奶龙与奶蛙群聊表情图鉴。",
                examples=("奶龙图鉴", "查看奶龙图鉴"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶龙图鉴", "查看奶龙图鉴", "打开奶龙图鉴", "看图鉴", "图库"),
            description="展示最近收录到图鉴里的奶龙和奶蛙图片及收录统计",
            example="奶龙图鉴",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return is_catalog_command(context.text)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        is_external_platform = runtime.platform != "feishu"
        assets = await runtime.run_blocking(
            runtime.store.catalog_assets,
            external_only=is_external_platform,
        )
        if not assets:
            await _reply_text(runtime, message, "图鉴还没有收集到群聊表情，先发几张奶图吧。")
            return ResponsePlan(handled=True)

        stats = await runtime.run_blocking(runtime.store.catalog_stats)
        reply_catalog = runtime.helper("reply_catalog")
        if callable(reply_catalog):
            await reply_catalog(message, assets, stats)
            return ResponsePlan(handled=True)

        gallery = []
        for asset in assets:
            if not await _is_asset_allowed(runtime, asset):
                continue
            caption = (
                f"#{asset.id:04d} · {DISPLAY_LABELS[asset.label]} · 出现 {asset.seen_count} 次"
            )
            if asset.discoverer_name:
                caption += f" · 首发：{asset.discoverer_name}"
            gallery.append({"source": asset.path, "caption": caption})
        if not gallery:
            await _reply_text(
                runtime, message, "图鉴还没有收集到可展示的奶图，先发几张奶图吧。"
            )
            return ResponsePlan(handled=True)
        result = await runtime.send_message(
            context.chat_id,
            {"gallery": gallery, "caption": format_catalog_caption(stats, len(gallery))},
            {"reply_to": context.message_id},
        )
        if not result.success:
            LOGGER.error("Failed to reply with catalog: %s", result.error)
        return ResponsePlan(handled=True)


class GuessGameMod(BaseBotMod):
    """盲盒猜图游戏 Mod（开局、抢答、公布答案、猜图积分榜）。"""

    spec = ModSpec(
        mod_id="guess_game",
        name="盲盒猜图",
        category="游戏",
        priority=8_500,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="猜图 / 公布答案 / 猜图榜",
                description="发送局部打码图，抢答「奶龙」「奶蛙」或「其他」赢积分；可随时公布答案或查积分榜。",
                examples=("猜图", "奶龙", "公布答案", "猜图榜"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("猜图", "盲盒猜图", "来一局", "猜一猜", "公布答案", "揭晓答案", "猜图榜"),
            description="开始盲盒猜图局部打码挑战、揭晓本局答案或查看猜图积分排行榜",
            example="猜图",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        text = context.text
        if (
            is_guess_start_command(text)
            or is_guess_reveal_command(text)
            or is_guess_ranking_command(text)
        ):
            return True
        guess_label = parse_guess_answer(text)
        return bool(
            guess_label
            and (not context.mentioned_bot or _allow_mentioned_guess_answer(context))
        )

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        text = context.text
        guess_lock = runtime.helper("guess_lock") or runtime.chat_lock(
            f"guess:{context.chat_id}"
        )

        if is_guess_start_command(text):
            start_guess = runtime.helper("start_guess")
            if callable(start_guess):
                await start_guess(message)
                return ResponsePlan(handled=True)
            await self._start_guess_default(context, message, runtime, guess_lock)
            return ResponsePlan(handled=True)

        if is_guess_reveal_command(text):
            async with guess_lock:
                round_ = await runtime.run_blocking(
                    runtime.store.open_guess_round,
                    chat_id=context.chat_id,
                )
                if round_:
                    await runtime.run_blocking(
                        runtime.store.close_guess_round,
                        round_id=round_.id,
                    )
            if not round_:
                await _reply_text(runtime, message, format_guess_no_open_round())
                return ResponsePlan(handled=True)
            await _reply_text(runtime, message, format_guess_reveal(round_))
            return ResponsePlan(handled=True)

        if is_guess_ranking_command(text):
            rankings = await runtime.run_blocking(
                runtime.store.guess_ranking,
                chat_id=context.chat_id,
            )
            await _reply_text(runtime, message, format_guess_ranking(rankings))
            return ResponsePlan(handled=True)

        guess_label = parse_guess_answer(text)
        if guess_label and (
            not context.mentioned_bot
            or getattr(runtime.channel, "guess_answers_with_mention", False)
        ):
            settle_guess = runtime.helper("settle_guess")
            if callable(settle_guess):
                await settle_guess(message, guess_label)
                return ResponsePlan(handled=True)
            await self._settle_guess_default(
                context, message, runtime, guess_lock, guess_label
            )
            return ResponsePlan(handled=True)

        return ResponsePlan(handled=False)

    async def _start_guess_default(
        self,
        context: MessageContext,
        message: Any,
        runtime: BotRuntime,
        guess_lock: Any,
    ) -> None:
        is_external_platform = runtime.platform != "feishu"
        async with guess_lock:
            round_ = await runtime.run_blocking(
                runtime.store.start_guess_round,
                chat_id=context.chat_id,
                external_only=is_external_platform,
            )
        if not round_ or not await _is_asset_allowed(runtime, round_.asset):
            await _reply_text(runtime, message, format_guess_no_assets())
            return
        puzzle = await runtime.run_blocking(
            try_make_puzzle_image,
            round_.asset.path.read_bytes(),
        )
        prompt = format_guess_prompt(
            mentioned_answers=getattr(runtime.channel, "guess_answers_with_mention", False)
        )
        if runtime.reply_image is not None:
            if puzzle is not None:
                await runtime.reply_image(message, puzzle, prompt)
            else:
                await runtime.reply_image(message, round_.asset.path, prompt)
        else:
            await _reply_text(runtime, message, prompt)

    async def _settle_guess_default(
        self,
        context: MessageContext,
        message: Any,
        runtime: BotRuntime,
        guess_lock: Any,
        guess_label: str,
    ) -> None:
        display_name = context.sender_name
        if not display_name:
            display_name = await runtime.channel.resolve(context.sender_id)
        async with guess_lock:
            round_ = await runtime.run_blocking(
                runtime.store.open_guess_round,
                chat_id=context.chat_id,
            )
            result = await runtime.run_blocking(
                runtime.store.settle_guess_round,
                chat_id=context.chat_id,
                guess=guess_label,
                sender_id=context.sender_id,
                display_name=display_name,
            )
        if result is None:
            return
        if result.first_correct:
            caption = format_guess_correct(result, display_name)
            if (
                round_
                and await _is_asset_allowed(runtime, round_.asset)
                and runtime.reply_image is not None
            ):
                await runtime.reply_image(message, round_.asset.path, caption)
            else:
                await _reply_text(runtime, message, caption)
        elif result.already_settled:
            await _reply_text(runtime, message, format_guess_already_settled())
        elif not result.correct:
            await _reply_text(runtime, message, format_guess_wrong())


class HunterRankingMod(BaseBotMod):
    """奶龙猎人榜（首发入典数排行榜）Mod。"""

    spec = ModSpec(
        mod_id="hunter_ranking",
        name="奶龙猎人榜",
        category="游戏",
        priority=8_400,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶龙猎人榜 / 猎人榜",
                description="查看首发新图入典数量最多的奶龙猎人排行榜。",
                examples=("奶龙猎人榜", "猎人榜"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("奶龙猎人榜", "猎人榜", "奶图猎人榜"),
            description="查看首发收录奶龙/奶蛙新图最多的猎人排行榜",
            example="奶龙猎人榜",
        ),
    )

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        return is_hunter_ranking_command(context.text)

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = _message_or_context(context)
        hunters = await runtime.run_blocking(runtime.store.hunter_rankings)
        await _reply_text(runtime, message, format_hunter_ranking(hunters))
        return ResponsePlan(handled=True)


__all__ = [
    "CatalogMod",
    "DailyStatsMod",
    "GuessGameMod",
    "HunterRankingMod",
    "format_catalog_caption",
    "format_daily_stats",
    "format_guess_already_settled",
    "format_guess_correct",
    "format_guess_no_assets",
    "format_guess_no_open_round",
    "format_guess_prompt",
    "format_guess_ranking",
    "format_guess_reveal",
    "format_guess_wrong",
    "format_hunter_ranking",
    "is_catalog_command",
    "is_daily_stats_command",
    "is_guess_ranking_command",
    "is_guess_reveal_command",
    "is_guess_start_command",
    "is_hunter_ranking_command",
    "parse_guess_answer",
]
