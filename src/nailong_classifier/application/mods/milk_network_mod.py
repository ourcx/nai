"""奶家人关系网 Mod：本群 CP 榜、个人奶族谱与双人奶缘分查询。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..context import MessageContext
from ..features.base import Workload
from ..features.milk_network import MilkNetworkRequest, _parse_network_request
from ..response import MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime


class MilkNetworkMod(BaseBotMod):
    """奶家人关系网 Mod：CP 榜、个人奶族谱与双人缘分查询。"""

    spec = ModSpec(
        mod_id="milk_network",
        name="奶家人关系网",
        category="奶名",
        priority=9_930,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶CP榜 / 我的奶族谱 / 我和 @群友 缘分",
                description="查看本群奶家人关系网、个人常配搭子与双人历史缘分。",
                examples=("奶CP榜", "我的奶族谱", "我和 @群友 缘分"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "奶CP榜",
                "奶家人关系网",
                "关系网",
                "CP榜",
                "我的奶族谱",
                "奶族谱",
                "配对记录",
                "查缘分",
                "奶缘分",
            ),
            description=(
                "查看本群奶家人关系网与 CP 排行、个人奶族谱历史搭子记录，"
                "或查询与指定群友的奶缘分"
            ),
            example="奶CP榜",
        ),
    )

    def _request_for(self, context: MessageContext) -> MilkNetworkRequest | None:
        if context.content_type not in {"text", "post"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return _parse_network_request(context)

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
        request: MilkNetworkRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        if context.chat_type != "group":
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": "奶家人关系网要在群里查看哦。"},
                        options=options,
                    ),
                ),
                handled=True,
            )

        if request.action == "leaderboard":
            board = await runtime.run_blocking(
                runtime.store.milk_pair_leaderboard,
                context.chat_id,
            )
            if not board["top_pairs"]:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": "本群还没有奶家人配对记录，先发「奶家人配对」攒点缘分吧！"
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            lines = [f"💞 本群奶家人关系网（累计 {board['total_records']} 次配对）"]
            for idx, item in enumerate(board["top_pairs"], 1):
                mutual = f" · 双向奔赴 {item['mutual_days']} 天" if item["mutual_days"] else ""
                lines.append(
                    f"{idx}. {item['left_name']} × {item['right_name']}："
                    f"{item['pair_count']} 次（均默契 {item['avg_compatibility']}%{mutual}）"
                )
            titles = []
            top = board["top_pairs"][0]
            titles.append(f"🏆 天选奶CP：{top['left_name']} × {top['right_name']}")
            if board["most_loyal"]:
                loyal = board["most_loyal"]
                titles.append(
                    f"💍 最专一奶友：{loyal['name']}"
                    f"（{loyal['ratio_percent']}% 都配到 {loyal['partner_name']}）"
                )
            if board["most_varied"]:
                varied = board["most_varied"]
                titles.append(
                    f"🦋 最花心奶友：{varied['name']}"
                    f"（已解锁 {varied['distinct_partners']} 位搭子）"
                )
            lines.append("")
            lines.extend(titles)
            text = "\n".join(lines)
            if runtime.platform == "feishu":
                card = {
                    "schema": "2.0",
                    "config": {"summary": {"content": lines[0]}},
                    "header": {
                        "template": "purple",
                        "title": {"tag": "plain_text", "content": "💞 奶家人关系网 · CP榜"},
                    },
                    "body": {
                        "elements": [
                            {"tag": "markdown", "content": "\n".join(lines[1:])},
                            {
                                "tag": "markdown",
                                "content": "发送「我的奶族谱」或「我和 @群友 缘分」查看更多",
                            },
                        ],
                    },
                }
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"card": card, "fallback_text": text},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            return ResponsePlan(
                messages=(MessageAction(content={"text": text}, options=options),),
                handled=True,
            )

        if request.action == "genealogy":
            data = await runtime.run_blocking(
                runtime.store.milk_family_genealogy,
                context.chat_id,
                context.sender_id,
            )
            if not data["partners"]:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    "你在本群还没有配对记录，"
                                    "先发「奶家人配对」开启你的奶族谱吧！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            lines = [
                f"📜 {data['user_name']} 的奶族谱",
                (
                    f"累计参与 {data['total_records']} 次配对，"
                    f"解锁 {data['distinct_partners']} 位奶搭子："
                ),
            ]
            for idx, item in enumerate(data["partners"], 1):
                mutual = f" · 双向 {item['mutual_days']} 天" if item["mutual_days"] else ""
                lines.append(
                    f"{idx}. {item['partner_name']}：同框 {item['pair_count']} 次"
                    f"（最高默契 {item['max_compatibility']}%{mutual}）"
                )
            if data["top_admirer"]:
                admirer = data["top_admirer"]
                lines.append(f"\n💘 最常抽到你的人：{admirer['name']}（{admirer['count']} 次）")
            return ResponsePlan(
                messages=(MessageAction(content={"text": "\n".join(lines)}, options=options),),
                handled=True,
            )

        # affinity
        if not request.target_user_id:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": "请 @ 一位群友来查缘分，例如：我和 @张三 缘分"},
                        options=options,
                    ),
                ),
                handled=True,
            )
        if request.target_user_id == context.sender_id:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": "自己跟自己当然是 100% 奶龙自恋狂啦，换个群友 @ 试试吧！"},
                        options=options,
                    ),
                ),
                handled=True,
            )
        info = await runtime.run_blocking(
            runtime.store.milk_pair_affinity,
            context.chat_id,
            context.sender_id,
            request.target_user_id,
        )
        lines = [
            f"✨ {info['user_name']} × {info['target_name']} 奶缘分档案",
            f"关系评级：{info['tier']}",
            f"名字/奶名契合度：{info['relevance_percent']}%",
        ]
        if info["total_pairs"] > 0:
            lines.append(
                f"历史配对：共 {info['total_pairs']} 次"
                f"（你抽到 TA {info['a_to_b']} 次，TA 抽到你 {info['b_to_a']} 次）"
            )
            if info["mutual_days"]:
                lines.append(f"双向奔赴：{info['mutual_days']} 天")
            lines.append(
                f"历史默契度：平均 {info['avg_compatibility']}% / 最高 {info['max_compatibility']}%"
            )
            if info["last_day"]:
                lines.append(f"最近同框：{info['last_day']}")
        else:
            lines.append("历史配对：暂无同框记录，快去发「奶家人配对」解锁吧！")
        return ResponsePlan(
            messages=(MessageAction(content={"text": "\n".join(lines)}, options=options),),
            handled=True,
        )
