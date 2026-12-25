"""第一届奶蛙创作大赛 Mod：活动总览、推广、创作灵感、作品登记、展播、打 call 与拉票。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ...domain.contest import (
    CONTEST_DOC_URL,
    CONTEST_TRACKS,
    TRACK_BY_KEY,
    build_cheer_pitch,
    build_contest_overview_card,
    build_promo_card,
    pick_inspiration,
)
from ..context import MessageContext
from ..features.base import Workload
from ..features.contest import ContestRequest, parse_contest_request
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)


def _raw_parent_id(message: Any) -> str | None:
    raw_value = getattr(message, "raw", None)
    raw = raw_value if isinstance(raw_value, dict) else {}
    nested = raw.get("message")
    if isinstance(nested, dict) and nested.get("parent_id"):
        return nested["parent_id"]
    parent_id = raw.get("parent_id")
    return parent_id if isinstance(parent_id, str) and parent_id else None


class ContestMod(BaseBotMod):
    """第一届奶蛙创作大赛 Mod（仅飞书开放）。"""

    spec = ModSpec(
        mod_id="contest",
        name="奶蛙创作大赛",
        category="创作",
        priority=9_938,
        workload=Workload.BACKGROUND,
        help_entries=(
            ModHelpEntry(
                command="奶蛙大赛 / 推广活动 / 创作灵感 / 登记作品 / 冠名播放",
                description=(
                    "查看第一届奶蛙创作大赛赛道与倒计时、抽脑洞选题、登记作品上墙，"
                    "优质作品支持群内冠名播放与定时轮播。"
                ),
                examples=(
                    "奶蛙大赛",
                    "创作灵感 小游戏",
                    "登记作品 美术馆 赛博荷塘夜游",
                    "展示作品",
                    "冠名播放",
                ),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "奶蛙大赛",
                "创作大赛",
                "活动",
                "投稿通道",
                "推广活动",
                "创作灵感",
                "登记作品",
                "作品列表",
                "展示作品",
                "冠名播放",
                "打call",
                "帮我拉票",
            ),
            description="查看第一届奶蛙创作大赛规则、赛道、灵感选题、作品登记、展播与打call拉票",
            example="奶蛙大赛",
        ),
    )

    def _request_for(self, context: MessageContext) -> ContestRequest | None:
        # 奶蛙创作大赛依托飞书文档与画板生态，仅在飞书开放；QQ 群已下线大赛功能。
        if context.platform != "feishu":
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return parse_contest_request(context.text)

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
        request: ContestRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        message = context.metadata.get("legacy_message")
        options = {"reply_to": context.message_id}

        async def run_contest() -> ResponsePlan | None:
            today = runtime.now().date()
            is_feishu = context.platform == "feishu"
            is_external_platform = runtime.platform != "feishu"

            def raw_user_id() -> str | None:
                if not is_feishu:
                    return None
                scope = getattr(runtime.channel, "scope", None)
                if scope is None or not hasattr(scope, "raw"):
                    return None
                try:
                    return scope.raw("user", context.sender_id)
                except ValueError:
                    return None

            def card_or_text(
                card: dict[str, Any],
                plain: str,
                *,
                mention_sender: bool = True,
            ) -> ResponsePlan:
                mention_open_id = raw_user_id() if mention_sender else None
                build_card_payload = runtime.helper("build_contest_card_payload")
                if build_card_payload is not None:
                    content = build_card_payload(
                        card,
                        plain,
                        mention_open_id=mention_open_id,
                    )
                elif is_feishu:
                    content = {"card": card, "fallback_text": plain}
                else:
                    content = {"text": plain}
                # 飞书奶龙横幅卡片已在卡内 @ 发送人，不再挂外层「回复 xxx」引用条。
                card_options = {} if is_feishu else options
                return ResponsePlan(
                    messages=(MessageAction(content=content, options=card_options),),
                    handled=True,
                )

            async def _fetch_showcase_pool(
                track_key: str | None = None,
            ) -> tuple[list[Any], list[tuple[str, Any]], dict[str, int] | None]:
                pool_helper = runtime.helper("contest_showcase_pool")
                if pool_helper is not None:
                    return await pool_helper(track_key)
                registrations = await runtime.run_blocking(
                    runtime.store.list_contest_entries,
                    track_key=track_key,
                    limit=-1,
                )
                return registrations, [], None

            if request.action == "overview":
                counts = await runtime.run_blocking(runtime.store.contest_track_counts)
                registrations, documents, submission_counts = await _fetch_showcase_pool()
                card, plain = build_contest_overview_card(
                    today,
                    entry_count=len(registrations) + len(documents),
                    track_counts=counts,
                    submission_counts=submission_counts,
                )
                return card_or_text(card, plain)

            if request.action == "promo":
                promo_helper = runtime.helper("contest_promo_card")
                if promo_helper is not None:
                    card, plain = await promo_helper(
                        today,
                        mention_all=request.mention_all and is_feishu,
                    )
                else:
                    counts = await runtime.run_blocking(runtime.store.contest_track_counts)
                    card, plain = build_promo_card(
                        today,
                        entry_count=sum(counts.values()),
                        mention_all=request.mention_all and is_feishu,
                    )
                return card_or_text(card, plain, mention_sender=not request.mention_all)

            if request.action == "inspire":
                track, idea_title, pitch = pick_inspiration(request.track_key)
                text = (
                    f"💡 奶蛙大赛灵感盲盒 · 【{track.name}】\n"
                    f"选题：{idea_title}\n"
                    f"脑洞：{pitch}\n"
                    f"规格参考：{track.spec_hint}\n"
                    f"不满意可以再发一次「创作灵感」或指定赛道（如「创作灵感 小游戏」）。"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )

            if request.action == "register":
                if not request.track_key or not request.title:
                    usage = (
                        "登记作品格式：\n"
                        "登记作品 <赛道> <作品名> [简介或作品链接]\n"
                        "示例：登记作品 美术馆 赛博荷塘夜游 霓虹雨夜里的抽象奶蛙\n"
                        "支持赛道：美术馆 / 放映厅 / 漫画社 / 游戏厅 / 造物局\n"
                        "小技巧：回复一张图片再发送本指令，会自动绑定为作品封面并在冠名播放时展示！"
                    )
                    return ResponsePlan(
                        messages=(MessageAction(content={"text": usage}, options=options),),
                        handled=True,
                    )
                resolve_fn = getattr(runtime.channel, "resolve", None)
                author_name = context.sender_name
                if not author_name and resolve_fn is not None:
                    author_name = await resolve_fn(context.sender_id, fallback="神秘奶友")
                author_name = author_name or "神秘奶友"

                reference_id = context.reply_to_message_id or _raw_parent_id(message)
                bound_asset = (
                    await runtime.run_blocking(
                        runtime.store.asset_for_reference,
                        reference_id,
                        external_only=is_external_platform,
                    )
                    if reference_id
                    else None
                )
                entry = await runtime.run_blocking(
                    runtime.store.add_contest_entry,
                    track_key=request.track_key,
                    title=request.title,
                    author_name=author_name,
                    author_id=context.sender_id,
                    summary=request.summary,
                    link_url=request.link_url,
                    asset_id=bound_asset.id if bound_asset is not None else None,
                )
                track = TRACK_BY_KEY[entry.track_key]
                doc_status = ""
                if is_feishu and hasattr(runtime.channel, "append_contest_entry"):
                    try:
                        sync_res = await runtime.channel.append_contest_entry(
                            wiki_token=track.wiki_token,
                            entry_id=entry.id,
                            track_name=track.name,
                            title=entry.title,
                            author_name=entry.author_name,
                            author_open_id=raw_user_id(),
                            summary=entry.summary,
                            link_url=entry.link_url,
                            image_path=str(bound_asset.path) if bound_asset is not None else None,
                        )
                        img_note = "（含封面图）" if sync_res.get("image_uploaded") else ""
                        row_note = (
                            f"第 {sync_res['row_index']} 行"
                            if sync_res.get("row_index")
                            else ""
                        )
                        doc_status = (
                            f"\n📄 已自动填入【{track.name}】作品表格"
                            f"{row_note}{img_note}：{track.doc_url}"
                        )
                    except Exception:
                        LOGGER.warning(
                            "Failed to append contest entry=%d to wiki=%s",
                            entry.id,
                            track.wiki_token,
                            exc_info=True,
                        )
                        doc_status = (
                            f"\n⚠️ 作品已入驻机器人展播墙，但写入【{track.name}】文档失败"
                            f"（请确认已给机器人开通该文档编辑权限）：{track.doc_url}"
                        )
                cover_note = "（已绑定封面图）" if entry.asset_id else ""
                reply_text = (
                    f"🎉 作品已登记入驻大赛展播墙！{cover_note}\n"
                    f"编号：#{entry.id} ｜ 赛道：{track.name}\n"
                    f"作品：《{entry.title}》 ｜ 作者：{entry.author_name}\n"
                    f"接下来可以发「冠名播放 {entry.id}」在群里试播，"
                    f"或发「帮我拉票 {entry.id}」生成拉票文案！"
                    f"{doc_status}"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": reply_text}, options=options),),
                    handled=True,
                )

            if request.action == "list":
                entries, documents, _ = await _fetch_showcase_pool(request.track_key)
                header = (
                    f"🎨 【{TRACK_BY_KEY[request.track_key].name}】作品墙"
                    if request.track_key and request.track_key in TRACK_BY_KEY
                    else "🎨 第一届奶蛙创作大赛 · 群内作品墙"
                )
                if not entries and not documents:
                    text = (
                        f"{header}\n"
                        "暂时没有可展播的作品，可以到赛道文档投稿。\n"
                        f"活动主文档：{CONTEST_DOC_URL}"
                    )
                    return ResponsePlan(
                        messages=(MessageAction(content={"text": text}, options=options),),
                        handled=True,
                    )
                lines = [header]
                for item in entries[:20]:
                    t = TRACK_BY_KEY.get(item.track_key, CONTEST_TRACKS[0])
                    badge = "👑优质 " if item.featured else ""
                    lines.append(
                        f"#{item.id} {badge}[{t.short_name}] 《{item.title}》 — "
                        f"{item.author_name}（🔥{item.cheer_count}）"
                    )
                for key, work in documents[: max(0, 20 - len(entries))]:
                    track = TRACK_BY_KEY[key]
                    lines.append(
                        f"[{track.short_name}] 《{work.title}》 {track.doc_url}#{work.anchor}"
                    )
                lines.append("\n发「展示作品」看展播，带编号的作品可以发「打call 编号」应援。")
                return ResponsePlan(
                    messages=(MessageAction(content={"text": "\n".join(lines)}, options=options),),
                    handled=True,
                )

            if request.action == "feature":
                assert request.entry_id is not None
                updated = await runtime.run_blocking(
                    runtime.store.set_contest_entry_featured,
                    request.entry_id,
                    True,
                )
                if updated is None:
                    not_found = (
                        f"没找到编号 #{request.entry_id} 的作品，发「作品列表」看看吧。"
                    )
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={"text": not_found},
                                options=options,
                            ),
                        ),
                        handled=True,
                    )
                text = (
                    f"🏆 已将 #{updated.id}《{updated.title}》"
                    f"（作者：{updated.author_name}）标记为【优质作品】！\n"
                    f"随机展播会优先选它，发「冠名播放 {updated.id}」可立即播放。"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )

            if request.action in {"showcase", "spotlight"}:
                entry = None
                if request.entry_id is not None:
                    entry = await runtime.run_blocking(
                        runtime.store.get_contest_entry,
                        request.entry_id,
                    )
                    if entry is None:
                        missing_msg = (
                            f"没找到编号 #{request.entry_id} 的作品，"
                            "发「作品列表」查看已有编号。"
                        )
                        return ResponsePlan(
                            messages=(
                                MessageAction(
                                    content={"text": missing_msg},
                                    options=options,
                                ),
                            ),
                            handled=True,
                        )
                is_spotlight = request.action == "spotlight"
                send_showcase = runtime.helper("send_contest_showcase_to_chat")
                if send_showcase is not None:
                    await send_showcase(
                        context.chat_id,
                        entry=entry,
                        track_key=request.track_key,
                        banner_reason="优质作品群内冠名播放" if is_spotlight else "参赛作品展播",
                        force_featured_style=is_spotlight,
                        reply_to_id=None if is_feishu else context.message_id,
                        mention_open_id=raw_user_id(),
                    )
                return None

            if request.action == "cheer":
                assert request.entry_id is not None
                entry = await runtime.run_blocking(
                    runtime.store.get_contest_entry,
                    request.entry_id,
                )
                if entry is None:
                    missing_msg = (
                        f"没找到编号 #{request.entry_id} 的作品，发「作品列表」看看吧。"
                    )
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={"text": missing_msg},
                                options=options,
                            ),
                        ),
                        handled=True,
                    )
                added, total = await runtime.run_blocking(
                    runtime.store.cheer_contest_entry,
                    entry.id,
                    context.sender_id,
                    today.isoformat(),
                )
                if added:
                    text = (
                        f"🔥 打 call 成功！已为 {entry.author_name} 的"
                        f"《{entry.title}》（#{entry.id}）送上精神鼓掌！\n"
                        f"当前热度：{total} 🔥"
                    )
                else:
                    text = (
                        f"你今天已经给 #{entry.id}《{entry.title}》打过 call 啦"
                        f"（当前热度 {total} 🔥），明天可以继续应援！"
                    )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )

            if request.action == "pitch":
                assert request.entry_id is not None
                entry = await runtime.run_blocking(
                    runtime.store.get_contest_entry,
                    request.entry_id,
                )
                if entry is None:
                    missing_msg = (
                        f"没找到编号 #{request.entry_id} 的作品，发「作品列表」看看吧。"
                    )
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={"text": missing_msg},
                                options=options,
                            ),
                        ),
                        handled=True,
                    )
                pitch_text = build_cheer_pitch(
                    entry_id=entry.id,
                    track_key=entry.track_key,
                    title=entry.title,
                    author_name=entry.author_name,
                    summary=entry.summary,
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": pitch_text}, options=options),),
                    handled=True,
                )

            return None

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name="contest",
                    lane="background",
                    run=run_contest,
                    fallback_messages=(
                        MessageAction(
                            content={"text": "大赛助手有点忙，稍后再试一次吧。"},
                            options=options,
                        ),
                    ),
                ),
            ),
            handled=True,
        )
