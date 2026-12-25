"""奶家圣诞特别篇 Mod：赛博平安果与圣诞袜许愿墙。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ...domain.christmas_event import (
    CHRISTMAS_APPLE_BITE_ACTION,
    CHRISTMAS_EGG_CHARACTER,
    CHRISTMAS_STOCKING_OPEN_ACTION,
    DAILY_APPLE_SEND_LIMIT,
    MAX_BLESSING_LENGTH,
    MAX_WISH_LENGTH,
    apple_tier_for_code,
    build_apple_leaderboard_card,
    build_christmas_hub_card,
    build_cyber_apple_card,
    build_stocking_card,
    christmas_season_year,
    format_christmas_closed_notice,
    is_christmas_event_active,
    pick_default_blessing,
    roll_apple_reward,
    roll_apple_tier,
    roll_stocking_reward,
)
from ..context import MessageContext
from ..features.base import Workload
from ..features.christmas import ChristmasEventRequest, parse_christmas_command
from ..response import MessageAction, ResponsePlan
from .base import BaseBotMod, CardActionHandler, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)


class ChristmasMod(BaseBotMod):
    """奶家圣诞特别篇旗舰 Mod（消息指令 + 自动帮助 + AI 目录 + 卡片回调）。"""

    spec = ModSpec(
        mod_id="christmas_event",
        name="奶家圣诞特别篇",
        category="游戏",
        priority=11_050,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command=(
                    "🎄 圣诞特别篇（12/24–12/27 限时）：圣诞活动 / 送平安果 @群友 祝福语 / "
                    "挂圣诞袜 愿望 / 拆圣诞袜 / 我的平安果 / 平安果榜"
                ),
                description=(
                    "互送赛博平安果（每日免费 3 颗），收礼人咬开随机掉奶币与平安签语；"
                    "挂圣诞袜许愿领圣诞奶龙回礼，更有机会解锁限定彩蛋角色「奶平安果」！"
                ),
                examples=(
                    "圣诞活动",
                    "送平安果 @群友 平安夜快乐",
                    "挂圣诞袜 明年不加班",
                    "拆圣诞袜",
                ),
                is_active=lambda now: is_christmas_event_active(now),
            ),
        ),
        ai_cues=ModAITool(
            cues=("圣诞", "平安果", "圣诞袜", "圣诞树", "圣诞活动", "圣诞特别篇", "平安夜"),
            description="奶家圣诞特别篇：查看圣诞树活动、互送赛博平安果、挂圣诞袜许愿、拆圣诞袜、查平安果榜",
            example="圣诞活动",
            is_active=lambda now: is_christmas_event_active(now),
        ),
    )

    @property
    def card_actions(self) -> Mapping[str, CardActionHandler]:
        return {
            CHRISTMAS_APPLE_BITE_ACTION: self._handle_apple_bite_card,
            CHRISTMAS_STOCKING_OPEN_ACTION: self._handle_stocking_open_card,
        }

    def matches(self, context: MessageContext) -> bool:
        return parse_christmas_command(context) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        request = parse_christmas_command(context)
        if request is None:
            return ResponsePlan()
        return await self._handle_request(context, request, runtime)

    def _wrap_card_payload(
        self,
        card: dict[str, Any],
        runtime: BotRuntime,
        *,
        fallback_text: str | None = None,
    ) -> dict[str, Any]:
        is_feishu = runtime.platform == "feishu"
        banner = runtime.banner("christmas")
        if is_feishu:
            payload: dict[str, Any] = {"card": card}
            if banner is not None:
                payload["card_banner"] = banner
            if fallback_text is not None:
                payload["fallback_text"] = fallback_text
            return payload
        if fallback_text is not None:
            return {"text": fallback_text}
        return card

    async def _handle_request(
        self,
        context: MessageContext,
        request: ChristmasEventRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        now = runtime.now()
        year = christmas_season_year(now)
        active = is_christmas_event_active(now)
        options = {"reply_to": context.message_id}
        is_feishu = context.platform == "feishu"

        def _wrap_xmas(card: dict[str, Any], fallback_text: str) -> ResponsePlan:
            content = self._wrap_card_payload(card, runtime, fallback_text=fallback_text)
            send_options = {} if is_feishu else options
            return ResponsePlan(
                messages=(MessageAction(content=content, options=send_options),),
                handled=True,
            )

        sender_label = await runtime.resolve_milk_plan_label(
            context.chat_id,
            context.sender_id,
            context.sender_name,
        )

        if request.action == "hub":
            snap = await runtime.run_blocking(
                runtime.store.christmas_tree_snapshot,
                chat_id=context.chat_id,
                viewer_id=context.sender_id,
                season_year=year,
            )
            card = build_christmas_hub_card(
                year=year,
                active=active,
                stockings=snap.stockings,
                total_apples=snap.total_apples,
                viewer_has_stocking=snap.viewer_has_stocking,
                viewer_stocking_opened=snap.viewer_stocking_opened,
                viewer_name=sender_label,
            )
            status_text = "12/24–12/27 限时开放中" if active else "活动已收官（可查看历史）"
            fallback = (
                f"🎄 {year} 奶家圣诞特别篇（{status_text}）\n"
                f"本群已挂 {len(snap.stockings)} 只圣诞袜 · "
                f"已互送 {snap.total_apples} 颗赛博平安果\n"
                "玩法：\n"
                "1. 送平安果 @群友 [祝福语]（每日免费 3 颗，收礼人咬开掉奶币与签语）\n"
                "2. 挂圣诞袜 [愿望] → 拆圣诞袜（领圣诞奶龙回礼）\n"
                f"3. 隐藏彩蛋：发送「{CHRISTMAS_EGG_CHARACTER}」或咬出金苹果解锁限定图鉴！"
            )
            return _wrap_xmas(card, fallback)

        if request.action == "apple_leaderboard":
            lb = await runtime.run_blocking(
                runtime.store.christmas_apple_leaderboard,
                chat_id=context.chat_id,
                season_year=year,
            )
            card = build_apple_leaderboard_card(
                year=year,
                top_receivers=lb.top_receivers,
                top_senders=lb.top_senders,
                total_apples=lb.total_apples,
            )
            lines = [f"🍎 {year} 本群平安果榜（累计互送 {lb.total_apples} 颗）"]
            if lb.top_receivers:
                lines.append("【最受欢迎收果王】")
                for idx, (name, cnt, ssr) in enumerate(lb.top_receivers[:5], start=1):
                    lines.append(f"{idx}. {name}：收到 {cnt} 颗（金苹果 {ssr}）")
            if lb.top_senders:
                lines.append("【圣诞散财派果王】")
                for idx, (name, cnt) in enumerate(lb.top_senders[:5], start=1):
                    lines.append(f"{idx}. {name}：送出 {cnt} 颗")
            return _wrap_xmas(card, "\n".join(lines))

        if request.action == "my_apples":
            summary = await runtime.run_blocking(
                runtime.store.my_christmas_apples,
                chat_id=context.chat_id,
                user_id=context.sender_id,
                season_year=year,
                now=now,
            )
            remaining_today = max(0, DAILY_APPLE_SEND_LIMIT - summary.today_sent_count)
            lines = [
                f"🍎 {sender_label} 的 {year} 赛博平安果背包",
                (
                    f"· 已送出：{summary.sent_count} 颗"
                    f"（今日还可免费送 {remaining_today}/{DAILY_APPLE_SEND_LIMIT} 颗）"
                ),
                (
                    f"· 已收到：{summary.received_count} 颗"
                    f"（已咬开 {summary.opened_count} 颗，含传说金苹果 {summary.golden_count} 颗）"
                ),
            ]
            if summary.unopened:
                lines.append(f"· 还有 {len(summary.unopened)} 颗未咬开：")
                for ap in summary.unopened[:5]:
                    lines.append(f"  - #{ap.apple_id} 来自 {ap.sender_name}：「{ap.blessing}」")
                lines.append("发「咬平安果」即可直接咬开最新一颗！")
            return ResponsePlan(
                messages=(MessageAction(content={"text": "\n".join(lines)}, options=options),),
                handled=True,
            )

        if not active:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": format_christmas_closed_notice()},
                        options=options,
                    ),
                ),
                handled=True,
            )

        if request.action == "send_apple":
            if request.target is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    "🍎 请 @一位想送祝福的群友哦！\n"
                                    "用法：送平安果 @群友 平安夜快乐，鸡腿管够！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            recipient_id = request.target.user_id
            recipient_label = await runtime.resolve_milk_plan_label(
                context.chat_id,
                recipient_id,
                request.target.name,
            )
            blessing = request.text_arg.strip()[:MAX_BLESSING_LENGTH]
            if not blessing:
                blessing = pick_default_blessing(
                    f"{context.sender_id}:{recipient_id}:{now.date().isoformat()}"
                )
            tier = roll_apple_tier()
            record, status, sent_today = await runtime.run_blocking(
                runtime.store.send_cyber_apple,
                chat_id=context.chat_id,
                sender_id=context.sender_id,
                sender_name=sender_label,
                recipient_id=recipient_id,
                recipient_name=recipient_label,
                blessing=blessing,
                tier_code=tier.code,
                daily_limit=DAILY_APPLE_SEND_LIMIT,
                now=now,
            )
            if status == "self_target":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "🍎 不能自己给自己塞平安果啦，快 @一位群友送祝福吧～"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if status == "daily_limit" or record is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"🍎 你今天已经派送满 {DAILY_APPLE_SEND_LIMIT} 颗赛博平安果啦，"
                                    "明天再来继续撒平安运吧～"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            card = build_cyber_apple_card(
                apple_id=record.apple_id,
                sender_name=record.sender_name,
                recipient_name=record.recipient_name,
                blessing=record.blessing,
                tier_code=record.tier_code,
                opened=False,
            )
            fallback = (
                f"🍎 {record.sender_name} 送给 {record.recipient_name} "
                f"一颗赛博平安果（#{record.apple_id}）！\n"
                f"💌 祝福：「{record.blessing}」\n"
                f"请 {record.recipient_name} 发送「咬平安果」或「咬平安果 {record.apple_id}」"
                "拆开领取随机奶币～"
                f"（今日已送 {sent_today}/{DAILY_APPLE_SEND_LIMIT}）"
            )
            return _wrap_xmas(card, fallback)

        if request.action == "bite_apple":
            summary = await runtime.run_blocking(
                runtime.store.my_christmas_apples,
                chat_id=context.chat_id,
                user_id=context.sender_id,
                season_year=year,
                now=now,
            )
            target_apple = None
            if request.apple_id:
                target_apple = next(
                    (a for a in summary.unopened if a.apple_id == request.apple_id),
                    None,
                )
            elif summary.unopened:
                target_apple = summary.unopened[0]
            if target_apple is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": "🍎 你当前没有未咬开的赛博平安果哦，快找群友讨一颗吧～"
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            tier = apple_tier_for_code(target_apple.tier_code)
            reward_cents, quote = roll_apple_reward(tier)
            record, status = await runtime.run_blocking(
                runtime.store.bite_cyber_apple,
                chat_id=context.chat_id,
                apple_id=target_apple.apple_id,
                claimer_id=context.sender_id,
                claimer_name=sender_label,
                reward_cents=reward_cents,
                bite_quote=quote,
                unlock_egg_character=CHRISTMAS_EGG_CHARACTER if tier.unlock_egg else None,
                now=now,
            )
            if record is None or status != "opened":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "🍎 这颗平安果已经被咬开或找不到啦～"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            card = build_cyber_apple_card(
                apple_id=record.apple_id,
                sender_name=record.sender_name,
                recipient_name=record.recipient_name,
                blessing=record.blessing,
                tier_code=record.tier_code,
                opened=True,
                reward_cents=record.reward_cents,
                bite_quote=record.bite_quote,
                egg_unlocked=record.egg_unlocked,
            )
            egg_note = (
                f"\n🎄 触发圣诞彩蛋！已点亮限定角色【{CHRISTMAS_EGG_CHARACTER}】！"
                if record.egg_unlocked
                else ""
            )
            fallback = (
                f"{tier.emoji} {record.recipient_name} 咬开了 {record.sender_name} "
                f"送的【{tier.name}】！\n"
                f"💰 获得 ${record.reward_cents / 100.0:.2f} 奶币\n"
                f"💌 祝福：{record.blessing}\n"
                f"✨ 签语：{record.bite_quote}{egg_note}"
            )
            return _wrap_xmas(card, fallback)

        if request.action == "hang_stocking":
            wish = request.text_arg.strip()[:MAX_WISH_LENGTH] or "新年暴富不加班，鸡腿天天管够！"
            rec, status = await runtime.run_blocking(
                runtime.store.hang_christmas_stocking,
                chat_id=context.chat_id,
                user_id=context.sender_id,
                user_name=sender_label,
                wish=wish,
                season_year=year,
                now=now,
            )
            if status == "already_opened":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"🧦 {sender_label}，你今年的圣诞袜已经拆过啦"
                                    f"（获得 ${rec.reward_cents / 100.0:.2f} 奶币）！\n"
                                    "发「圣诞树」可以围观大家的圣诞愿望墙～"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            card = build_stocking_card(
                year=year,
                owner_name=rec.user_name,
                wish=rec.wish,
                opened=False,
                total_group_stockings=rec.total_group_stockings,
                updated=rec.updated,
            )
            verb = "更新了圣诞袜上的愿望" if rec.updated else "把圣诞袜挂上了本群圣诞树"
            fallback = (
                f"🧦 {rec.user_name} {verb}（全群第 {rec.total_group_stockings} 只）！\n"
                f"✨ 心愿：{rec.wish}\n"
                "发送「拆圣诞袜」即可领取圣诞奶龙回礼！"
            )
            return _wrap_xmas(card, fallback)

        # open_stocking
        reward_cents, santa_reply, unlock_egg = roll_stocking_reward()
        rec, status = await runtime.run_blocking(
            runtime.store.open_christmas_stocking,
            chat_id=context.chat_id,
            user_id=context.sender_id,
            user_name=sender_label,
            season_year=year,
            reward_cents=reward_cents,
            santa_reply=santa_reply,
            unlock_egg_character=CHRISTMAS_EGG_CHARACTER if unlock_egg else None,
            now=now,
        )
        if status == "not_found" or rec is None:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={
                            "text": (
                                "🧦 你还没往本群圣诞树上挂袜子呢！"
                                "先发「挂圣诞袜 你的愿望」再拆礼吧～"
                            )
                        },
                        options=options,
                    ),
                ),
                handled=True,
            )
        if status == "already_opened":
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={
                            "text": (
                                f"🎁 你的 {year} 圣诞袜已经拆开过啦"
                                f"（当时获得 ${rec.reward_cents / 100.0:.2f} 奶币）！"
                            )
                        },
                        options=options,
                    ),
                ),
                handled=True,
            )
        card = build_stocking_card(
            year=year,
            owner_name=rec.user_name,
            wish=rec.wish,
            opened=True,
            reward_cents=rec.reward_cents,
            santa_reply=rec.santa_reply,
            egg_unlocked=rec.egg_unlocked,
            total_group_stockings=rec.total_group_stockings,
        )
        egg_note = (
            f"\n🎄 袜底惊喜！解锁圣诞限定角色【{CHRISTMAS_EGG_CHARACTER}】！"
            if rec.egg_unlocked
            else ""
        )
        fallback = (
            f"🎁 {rec.user_name} 拆开了圣诞袜，获得 ${rec.reward_cents / 100.0:.2f} 奶币！\n"
            f"✨ 原愿望：{rec.wish}\n"
            f"{rec.santa_reply}{egg_note}"
        )
        return _wrap_xmas(card, fallback)

    async def _handle_apple_bite_card(self, event: Any, runtime: BotRuntime) -> None:
        apple_id = str(event.value.get("apple_id") or "").strip()
        claimer_id = (event.operator_id or "").strip()
        if not apple_id or not claimer_id:
            return
        async with runtime.chat_lock(event.chat_id):
            now = runtime.now()
            claimer_label = await runtime.resolve_milk_plan_label(event.chat_id, claimer_id, None)
            summary = await runtime.run_blocking(
                runtime.store.my_christmas_apples,
                chat_id=event.chat_id,
                user_id=claimer_id,
                season_year=christmas_season_year(now),
                now=now,
            )
            target_apple = next((a for a in summary.unopened if a.apple_id == apple_id), None)
            if target_apple is None:
                return
            tier = apple_tier_for_code(target_apple.tier_code)
            reward_cents, quote = roll_apple_reward(tier)
            rec, status = await runtime.run_blocking(
                runtime.store.bite_cyber_apple,
                chat_id=event.chat_id,
                apple_id=apple_id,
                claimer_id=claimer_id,
                claimer_name=claimer_label,
                reward_cents=reward_cents,
                bite_quote=quote,
                unlock_egg_character=CHRISTMAS_EGG_CHARACTER if tier.unlock_egg else None,
                now=now,
            )
            if rec is None or status != "opened":
                return
            updated_card = build_cyber_apple_card(
                apple_id=rec.apple_id,
                sender_name=rec.sender_name,
                recipient_name=rec.recipient_name,
                blessing=rec.blessing,
                tier_code=rec.tier_code,
                opened=True,
                reward_cents=rec.reward_cents,
                bite_quote=rec.bite_quote,
                egg_unlocked=rec.egg_unlocked,
            )
            wrapped = self._wrap_card_payload(updated_card, runtime)
            upd = await runtime.update_card_message(event.message_id, wrapped)
            if not upd.success:
                LOGGER.warning("Failed to update cyber apple card: %s", upd.error)

    async def _handle_stocking_open_card(self, event: Any, runtime: BotRuntime) -> None:
        claimer_id = (event.operator_id or "").strip()
        if not claimer_id:
            return
        async with runtime.chat_lock(event.chat_id):
            now = runtime.now()
            year = int(event.value.get("season_year") or christmas_season_year(now))
            claimer_label = await runtime.resolve_milk_plan_label(event.chat_id, claimer_id, None)
            reward_cents, santa_reply, unlock_egg = roll_stocking_reward()
            rec, status = await runtime.run_blocking(
                runtime.store.open_christmas_stocking,
                chat_id=event.chat_id,
                user_id=claimer_id,
                user_name=claimer_label,
                season_year=year,
                reward_cents=reward_cents,
                santa_reply=santa_reply,
                unlock_egg_character=CHRISTMAS_EGG_CHARACTER if unlock_egg else None,
                now=now,
            )
            if rec is None or status != "opened":
                return
            updated_card = build_stocking_card(
                year=year,
                owner_name=rec.user_name,
                wish=rec.wish,
                opened=True,
                reward_cents=rec.reward_cents,
                santa_reply=rec.santa_reply,
                egg_unlocked=rec.egg_unlocked,
                total_group_stockings=rec.total_group_stockings,
            )
            wrapped = self._wrap_card_payload(updated_card, runtime)
            upd = await runtime.update_card_message(event.message_id, wrapped)
            if not upd.success:
                await runtime.send_message(event.chat_id, wrapped, None)
