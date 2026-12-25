"""奶家年度报告 Mod：个人年度报告与群年度报告长图海报、卡片、H5 链接及语音彩蛋。"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Literal

from ...domain.annual_report import (
    build_annual_web_url,
    build_group_annual_card,
    build_group_annual_speech_line,
    build_personal_annual_card,
    build_personal_annual_speech_line,
    format_group_report_text,
    format_personal_report_text,
)
from ...imaging.annual_report_poster import (
    render_group_annual_poster,
    render_personal_annual_poster,
)
from ..context import MessageContext
from ..features.annual_report import (
    AnnualReportRequest,
    _strip_mentions,
    parse_annual_report_request,
)
from ..features.base import Workload
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime


def _default_annual_web_url(
    platform: str,
    *,
    year: int,
    scope: Literal["personal", "group"],
    chat_hash: str | None = None,
    user_hash: str | None = None,
) -> str | None:
    """QQ 群外网无法访问开发机内网 IP；仅在配置了公网域名时才附带 H5 链接。"""
    if platform == "qq":
        public_base = os.getenv("NAILONG_PUBLIC_WEB_BASE_URL", "").strip()
        if not public_base:
            return None
        return build_annual_web_url(
            year=year,
            scope=scope,
            chat_hash=chat_hash,
            user_hash=user_hash,
            base_url=public_base,
        )
    return build_annual_web_url(
        year=year,
        scope=scope,
        chat_hash=chat_hash,
        user_hash=user_hash,
    )


class AnnualReportMod(BaseBotMod):
    """奶家年度报告 Mod（支持个人版与群聊版，含长图海报、H5 链接与语音彩蛋）。"""

    spec = ModSpec(
        mod_id="annual_report",
        name="奶家年度报告",
        category="设置",
        priority=8_950,
        workload=Workload.BACKGROUND,
        help_entries=(
            ModHelpEntry(
                command="年度报告 / 群年度报告",
                description=(
                    "生成个人或本群的奶家年度总结长图海报与 H5 翻页报告"
                    "（可指定年份，如「2026 年度报告」）。"
                ),
                examples=("年度报告", "群年度报告", "2026 年度报告"),
            ),
        ),
        ai_cues=ModAITool(
            cues=("年度报告", "群年度报告", "年报", "群年报", "年度总结", "年度账单", "年度记忆"),
            description="生成个人或本群的奶家年度报告长图海报与 H5 翻页总结",
            example="年度报告",
        ),
    )

    def _request_for(self, context: MessageContext) -> AnnualReportRequest | None:
        if context.content_type not in {"text", "post"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        cleaned = _strip_mentions(context)
        return parse_annual_report_request(cleaned)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan(handled=False)
        return await self._build_plan(context, request, runtime)

    async def _build_plan(
        self,
        context: MessageContext,
        request: AnnualReportRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        target_year = request.year or runtime.now().year

        if request.scope == "group" and context.chat_type not in {"group", "topic"}:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={
                            "text": (
                                "群年度报告要在群里发送「群年度报告」查看哦，"
                                "私聊可以直接发「年度报告」看个人版！"
                            )
                        },
                        options=options,
                    ),
                ),
                handled=True,
            )

        def _resolve_web_url(
            *,
            year: int,
            scope: Literal["personal", "group"],
            chat_hash: str | None = None,
            user_hash: str | None = None,
        ) -> str | None:
            web_url_helper = runtime.helper("annual_web_url_for_channel")
            if web_url_helper is not None:
                return web_url_helper(
                    year=year,
                    scope=scope,
                    chat_hash=chat_hash,
                    user_hash=user_hash,
                )
            return _default_annual_web_url(
                runtime.platform,
                year=year,
                scope=scope,
                chat_hash=chat_hash,
                user_hash=user_hash,
            )

        async def run_annual_report() -> ResponsePlan:
            today_tag = runtime.now().strftime("%Y%m%d")
            send_speech = runtime.helper("send_annual_report_speech")
            is_feishu = runtime.platform == "feishu"

            if request.scope == "group":
                report = await runtime.run_blocking(
                    runtime.store.group_annual_report,
                    year=target_year,
                    chat_id=context.chat_id,
                )
                web_url = _resolve_web_url(
                    year=target_year,
                    scope="group",
                    chat_hash=report.chat_hash,
                )
                fallback_text = format_group_report_text(report, web_url=web_url)
                poster_bytes = await runtime.run_blocking(
                    render_group_annual_poster,
                    report,
                    assets_dir=runtime.store.assets_dir,
                )
                voice, spoken_text = build_group_annual_speech_line(report)

                async def _send_group_speech() -> ResponsePlan | None:
                    if send_speech is not None:
                        await send_speech(
                            context.chat_id,
                            voice,
                            spoken_text,
                            reply_to=context.message_id,
                            user_id=context.sender_id,
                        )
                    return None

                speech_tasks = (
                    (
                        AsyncTask(
                            name=f"annual_report_speech:group:{target_year}",
                            run=_send_group_speech,
                            lane="proactive",
                        ),
                    )
                    if runtime.speech_dispatcher is not None and send_speech is not None
                    else ()
                )
                if is_feishu:
                    card = build_group_annual_card(report, web_url=web_url)
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={
                                    "card": card,
                                    "card_banner": {
                                        "source": poster_bytes,
                                        "cache_key": (
                                            f"annual:group:{target_year}:"
                                            f"{report.chat_hash[:12]}:{today_tag}:{report.total_observations}"
                                        ),
                                        "alt": f"{target_year} 本群奶家年度报告长图",
                                        "preview": True,
                                    },
                                    "fallback_text": fallback_text,
                                },
                                options=options,
                            ),
                        ),
                        tasks=speech_tasks,
                        handled=True,
                    )
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"image": {"source": poster_bytes}},
                            options=options,
                        ),
                        MessageAction(
                            content={"text": fallback_text},
                            options=options,
                        ),
                    ),
                    tasks=speech_tasks,
                    handled=True,
                )

            # 个人年度报告始终汇总该用户在所有奶龙群的完整数据；若在群内触发，额外提供本群报告按钮。
            current_group_hash = (
                runtime.store.identity_hash(context.chat_id)
                if context.chat_type in {"group", "topic"}
                else None
            )
            report = await runtime.run_blocking(
                runtime.store.personal_annual_report,
                year=target_year,
                sender_id=context.sender_id,
                chat_id=None,
                fallback_name=context.sender_name,
            )
            web_url = _resolve_web_url(
                year=target_year,
                scope="personal",
                chat_hash=None,
                user_hash=report.user_hash,
            )
            group_web_url = (
                _resolve_web_url(
                    year=target_year,
                    scope="group",
                    chat_hash=current_group_hash,
                )
                if current_group_hash
                else None
            )
            fallback_text = format_personal_report_text(report, web_url=web_url)
            poster_bytes = await runtime.run_blocking(
                render_personal_annual_poster,
                report,
                assets_dir=runtime.store.assets_dir,
            )
            voice, spoken_text = build_personal_annual_speech_line(report)

            async def _send_personal_speech() -> ResponsePlan | None:
                if send_speech is not None:
                    await send_speech(
                        context.chat_id,
                        voice,
                        spoken_text,
                        reply_to=context.message_id,
                        user_id=context.sender_id,
                    )
                return None

            speech_tasks = (
                (
                    AsyncTask(
                        name=f"annual_report_speech:personal:{target_year}",
                        run=_send_personal_speech,
                        lane="proactive",
                    ),
                )
                if runtime.speech_dispatcher is not None and send_speech is not None
                else ()
            )
            if is_feishu:
                card = build_personal_annual_card(
                    report,
                    web_url=web_url,
                    group_web_url=group_web_url,
                )
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "card": card,
                                "card_banner": {
                                    "source": poster_bytes,
                                    "cache_key": (
                                        f"annual:personal:{target_year}:{report.user_hash[:12]}:"
                                        f"{(report.chat_hash or 'all')[:8]}:{today_tag}:"
                                        f"{report.total_observations}"
                                    ),
                                    "alt": f"{target_year} 奶家个人年度报告长图",
                                    "preview": True,
                                },
                                "fallback_text": fallback_text,
                            },
                            options=options,
                        ),
                    ),
                    tasks=speech_tasks,
                    handled=True,
                )
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"image": {"source": poster_bytes}},
                        options=options,
                    ),
                    MessageAction(
                        content={"text": fallback_text},
                        options=options,
                    ),
                ),
                tasks=speech_tasks,
                handled=True,
            )

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name=f"annual_report:{request.scope}:{target_year}",
                    run=run_annual_report,
                    lane="annual_report",
                    fallback_messages=(
                        MessageAction(
                            content={
                                "text": "奶龙正在加班翻账本，年度报告排队太挤啦，稍后再试一次吧！"
                            },
                            options=options,
                        ),
                    ),
                ),
            ),
            handled=True,
        )
