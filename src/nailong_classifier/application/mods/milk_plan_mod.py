"""奶力计划与奶家小卖部经济体系 Mod。"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...domain.annual_report import DEFAULT_WEB_BASE_URL
from ...domain.milk_plan import (
    MILK_PLAN_PAY_ACTION,
    MILK_PLAN_QUICK_QUOTE_ACTION,
    MILK_RED_PACKET_CLAIM_ACTION,
    build_milk_plan_leaderboard_card,
    build_milk_plan_paid_card,
    build_milk_plan_quota_from_wallet,
    build_milk_plan_quote_card,
    build_milk_plan_usage_card,
    build_milk_red_packet_card,
    calculate_milk_plan_quote,
    format_milk_plan_leaderboard_text,
    format_milk_plan_paid_text,
    format_milk_plan_quote_text,
    format_milk_plan_usage_text,
    format_milk_red_packet_text,
    pick_red_packet_worst_roast,
)
from ...domain.milk_shop import (
    MILK_BOMB_PASS_ACTION,
    MILK_SHOP_BUY_ACTION,
    SHOP_PRICE_BLIND_BOX_CENTS,
    SHOP_PRICE_BOMB_CENTS,
    SHOP_PRICE_CLEAR_CURSE_CENTS,
    SHOP_PRICE_CURSE_CENTS,
    SHOP_PRICE_HEIST_CENTS,
    SHOP_PRICE_MEGAPHONE_CENTS,
    SHOP_PRICE_RENAME_CENTS,
    SHOP_PRICE_SCRATCH_CENTS,
    SHOP_PRICE_SHIELD_CENTS,
    build_3d_showcase_card,
    build_milk_bomb_card,
    build_milk_curse_card,
    build_milk_heist_card,
    build_milk_megaphone_card,
    build_milk_scratch_card,
    build_milk_shop_card,
    build_milk_shop_receipt_card,
    format_3d_showcase_text,
    format_milk_shop_text,
    resolve_3d_figurine,
)
from ..context import MessageContext, target_mentions
from ..dispatch import ResponseBundle
from ..features.base import Workload
from ..features.milk_plan import MilkPlanRequest, parse_milk_plan_request
from ..response import MessageAction, ResponsePlan
from .base import BaseBotMod, CardActionHandler, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)
_DEFAULT_ASSET_DIR = Path(__file__).resolve().parents[2] / "assets"
_SHOP_ACTION_TO_ITEM: dict[str, str] = {
    "scratch": "scratch",
    "bomb": "bomb",
    "buy_shield": "shield",
    "buy_blind_box": "blind_box",
    "buy_rename": "rename",
}


class MilkPlanMod(BaseBotMod):
    """奶力计划与奶家小卖部经济玩法 Mod（消息指令 + 卡片交互 + 自动帮助 + AI 路由）。"""

    spec = ModSpec(
        mod_id="milk_plan",
        name="奶力计划与奶家小卖部",
        category="游戏",
        priority=9_832,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="⚡ 奶力查询 / 奶币榜：查奶力 [@群友] / 奶力榜 / 富豪榜",
                description="查看个人或群友当月奶力余额、鸡腿加量包与活跃度明细，以及本群奶币富豪榜。",
                examples=("查奶力", "查奶力 @群友", "奶力榜"),
            ),
            ModHelpEntry(
                command=(
                    "🍗 奶力投喂与红包：投喂 [@群友] [金额] [备注] / "
                    "发红包 [金额] [个数] [祝福语]"
                ),
                description="生成奶力补给收款单让群友扫码爆米投喂，或消耗奶币在群里发拼手气奶币红包。",
                examples=("投喂 @群友 10 加急需求", "发红包 20 5 吃鸡腿"),
            ),
            ModHelpEntry(
                command=(
                    "🏪 奶家小卖部：奶店 / 刮刮乐 / 丢炸弹 / 打劫 @群友 / "
                    "反伤甲 / 赐黑称 @群友 黑称 / 洗白 / 大喇叭 内容 / 买盲盒券 / 买改名卡"
                ),
                description=(
                    "逛小卖部消耗奶币玩暴击刮刮乐、鸡腿传球炸弹、打劫、穿戴 24 小时奶蛙反伤甲、"
                    "给群友贴 2 小时黑称或用洗白卡恢复原名、喊大喇叭及购买道具券。"
                ),
                examples=(
                    "奶店",
                    "刮刮乐",
                    "丢炸弹",
                    "打劫 @群友",
                    "反伤甲",
                    "赐黑称 @群友 荷叶保安",
                ),
            ),
            ModHelpEntry(
                command="🗿 3D手办展柜：3D手办 [角色名]",
                description="打开奶龙 / 奶蛙等 3D 手办交互展柜卡片，在线旋转欣赏奶家手办模型。",
                examples=("3D手办", "3D手办 奶蛙"),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "奶力",
                "查奶力",
                "奶币",
                "奶力榜",
                "投喂",
                "发红包",
                "奶店",
                "小卖部",
                "刮刮乐",
                "炸弹",
                "打劫",
                "反伤甲",
                "黑称",
                "洗白",
                "大喇叭",
                "3D手办",
            ),
            description=(
                "奶力计划与奶家小卖部：查奶力余额、奶币榜、投喂爆米、发拼手气红包、"
                "逛小卖部、刮刮乐、传球炸弹、打劫、买反伤甲、贴黑称/洗白、大喇叭与 3D 手办展柜"
            ),
            example="奶店",
        ),
    )

    @property
    def card_actions(self) -> Mapping[str, CardActionHandler]:
        return {
            MILK_SHOP_BUY_ACTION: self._handle_shop_buy_card,
            MILK_BOMB_PASS_ACTION: self._handle_bomb_pass_card,
            MILK_RED_PACKET_CLAIM_ACTION: self._handle_red_packet_claim_card,
            MILK_PLAN_QUICK_QUOTE_ACTION: self._handle_quick_quote_card,
            MILK_PLAN_PAY_ACTION: self._handle_pay_card,
        }

    def _request_for(self, context: MessageContext) -> MilkPlanRequest | None:
        if context.content_type not in {"text", "post"}:
            return None
        if not (context.mentioned_bot or context.chat_type == "p2p"):
            return None
        return parse_milk_plan_request(
            context.text,
            mentions=target_mentions(context),
            all_mentions=context.mentions,
            mentioned_bot=context.mentioned_bot,
        )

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

    def _wrap_card_payload(
        self,
        card: dict[str, Any],
        runtime: BotRuntime,
        *,
        banner_key: str,
        platform: str | None = None,
        fallback_text: str | None = None,
    ) -> dict[str, Any]:
        target_platform = platform if platform is not None else runtime.platform
        if target_platform == "feishu":
            payload: dict[str, Any] = {"card": card}
            banner = runtime.banner(banner_key)
            if banner is not None:
                payload["card_banner"] = banner
            if fallback_text is not None:
                payload["fallback_text"] = fallback_text
            return payload
        if fallback_text is not None:
            return {"text": fallback_text}
        return card

    async def _upload_milk_plan_qr_key(self, runtime: BotRuntime) -> str | None:
        helper = runtime.helper("upload_milk_plan_qr_key")
        if callable(helper):
            return await helper()
        uploader = getattr(runtime.channel, "upload_card_image", None)
        qr_path = (runtime.asset_dir or _DEFAULT_ASSET_DIR) / "card-qr-milk-plan.png"
        if not callable(uploader) or not qr_path.is_file():
            return None
        return await uploader(
            qr_path,
            cache_key="card-qr-milk-plan-v1",
        )

    async def _send_with_optional_speech(
        self,
        runtime: BotRuntime,
        bundle: ResponseBundle,
    ) -> bool:
        if runtime.speech_dispatcher is None:
            return False
        sender = runtime.send_text_with_optional_speech
        if sender is None and runtime.responses is not None:
            sender = getattr(runtime.responses, "send_text_with_optional_speech", None)
        if not callable(sender):
            return False
        await sender(bundle)
        return True

    async def _execute_milk_shop_buy(
        self,
        runtime: BotRuntime,
        *,
        chat_id: str,
        buyer_id: str,
        buyer_name: str,
        item: str,
        platform: str,
    ) -> list[dict[str, Any]]:
        now = runtime.now()
        if item == "scratch":
            sc_res, sc_status = await runtime.run_blocking(
                runtime.store.play_milk_scratch,
                chat_id=chat_id,
                user_id=buyer_id,
                user_name=buyer_name,
                cost_cents=SHOP_PRICE_SCRATCH_CENTS,
                now=now,
            )
            if sc_status == "insufficient_balance" or sc_res is None:
                return [{"text": f"{buyer_name} 的奶币不足 $10.00，暂时刮不了刮刮乐哦。"}]
            fallback = (
                f"🎰 {buyer_name} 刮刮乐结果：{sc_res.tier}"
                f"（奖金 ${sc_res.reward_cents / 100.0:.2f}）"
            )
            banner_key = "paid" if sc_res.tier in {"jackpot", "double"} else "shop"
            out: list[dict[str, Any]] = [
                self._wrap_card_payload(
                    build_milk_scratch_card(
                        player_name=buyer_name,
                        tier=sc_res.tier,
                        cost_cents=sc_res.cost_cents,
                        reward_cents=sc_res.reward_cents,
                        remaining_cents=sc_res.remaining_cents,
                    ),
                    runtime,
                    banner_key=banner_key,
                    platform=platform,
                    fallback_text=fallback,
                )
            ]
            if sc_res.red_packet is not None:
                pkt = sc_res.red_packet
                rp_fallback = format_milk_red_packet_text(
                    sender_name=pkt.sender_name,
                    total_cents=pkt.total_cents,
                    total_count=pkt.total_count,
                    claimed_count=pkt.claimed_count,
                    blessing=pkt.blessing,
                )
                out.append(
                    self._wrap_card_payload(
                        build_milk_red_packet_card(
                            packet_id=pkt.packet_id,
                            sender_name=pkt.sender_name,
                            total_cents=pkt.total_cents,
                            remaining_cents=pkt.remaining_cents,
                            total_count=pkt.total_count,
                            claimed_count=pkt.claimed_count,
                            blessing=pkt.blessing,
                            status=pkt.status,
                            claims=(),
                        ),
                        runtime,
                        banner_key="red_packet",
                        platform=platform,
                        fallback_text=rp_fallback,
                    )
                )
            return out

        if item == "bomb":
            bomb_id, b_status = await runtime.run_blocking(
                runtime.store.create_milk_bomb,
                chat_id=chat_id,
                starter_id=buyer_id,
                starter_name=buyer_name,
                cost_cents=SHOP_PRICE_BOMB_CENTS,
                now=now,
            )
            if b_status == "insufficient_balance" or bomb_id is None:
                return [{"text": f"{buyer_name} 的奶币不足 $15.00，暂时买不起鸡腿传球炸弹哦。"}]
            fb = f"💣 {buyer_name} 往群里丢了一颗鸡腿传球炸弹！快点按钮接棒白嫖 +$2！"
            return [
                self._wrap_card_payload(
                    build_milk_bomb_card(
                        bomb_id=bomb_id,
                        starter_name=buyer_name,
                        pass_count=0,
                        exploded=False,
                        history=(),
                    ),
                    runtime,
                    banner_key="red_packet",
                    platform=platform,
                    fallback_text=fb,
                )
            ]

        if item == "shield":
            wallet, status = await runtime.run_blocking(
                runtime.store.buy_milk_shield,
                chat_id=chat_id,
                user_id=buyer_id,
                user_name=buyer_name,
                price_cents=SHOP_PRICE_SHIELD_CENTS,
                now=now,
            )
            if status == "already_active":
                return [{"text": f"{buyer_name}，你身上已经穿着奶蛙反伤甲了，不用重复买哦！"}]
            if status == "insufficient_balance" or wallet is None:
                return [{"text": f"{buyer_name} 的奶币不足 $12.00，暂时买不了奶蛙反伤甲哦。"}]
            next_tip = (
                "奶蛙反伤甲已穿戴（24 小时有效）！下次谁打劫或给你贴黑称，100% 反弹回对方脑门。"
            )
            title, price_cents = "🛡️ 奶蛙反伤甲", SHOP_PRICE_SHIELD_CENTS
        elif item == "blind_box":
            wallet, status = await runtime.run_blocking(
                runtime.store.buy_blind_box_reset,
                chat_id=chat_id,
                user_id=buyer_id,
                user_name=buyer_name,
                price_cents=SHOP_PRICE_BLIND_BOX_CENTS,
                now=now,
            )
            if status == "not_needed":
                return [
                    {"text": f"{buyer_name}，你今天还没抽过盲盒呢，先免费抽一次再来买加抽券吧！"}
                ]
            if status == "insufficient_balance" or wallet is None:
                return [{"text": f"{buyer_name} 的奶币不足 $15.00，暂时买不了盲盒加抽券哦。"}]
            next_tip = "今日盲盒次数已重置！现在可以直接发「@奶龙 奶家族盲盒」再抽一发。"
            title, price_cents = "🎁 盲盒加抽券", SHOP_PRICE_BLIND_BOX_CENTS
        elif item == "rename":
            wallet, status = await runtime.run_blocking(
                runtime.store.buy_rename_cooldown_reset,
                chat_id=chat_id,
                user_id=buyer_id,
                user_name=buyer_name,
                price_cents=SHOP_PRICE_RENAME_CENTS,
                now=now,
            )
            if status == "not_needed":
                return [
                    {
                        "text": (
                            f"{buyer_name}，你目前没有改名冷却，"
                            "直接发「取奶名 新名字」就能免费改！"
                        )
                    }
                ]
            if status == "insufficient_balance" or wallet is None:
                return [{"text": f"{buyer_name} 的奶币不足 $20.00，暂时买不了免冷却改名卡哦。"}]
            next_tip = "7 天改名冷却已清空！现在可以直接发「@奶龙 取奶名 新名字」立刻换名。"
            title, price_cents = "🏷️ 免冷却改名卡", SHOP_PRICE_RENAME_CENTS
        else:
            return [{"text": "小卖部暂时没有这件商品哦，发「奶店」看看货架吧。"}]

        fallback = (
            f"购买成功：{buyer_name} 购入 {title}（-${price_cents / 100.0:.2f}），"
            f"剩余 ${wallet.total_available_cents / 100.0:.2f}。{next_tip}"
        )
        return [
            self._wrap_card_payload(
                build_milk_shop_receipt_card(
                    buyer_name=buyer_name,
                    item_title=title,
                    price_cents=price_cents,
                    remaining_cents=wallet.total_available_cents,
                    next_tip=next_tip,
                ),
                runtime,
                banner_key="paid",
                platform=platform,
                fallback_text=fallback,
            )
        ]

    async def _handle_request(
        self,
        context: MessageContext,
        request: MilkPlanRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        options = {} if context.platform == "feishu" else {"reply_to": context.message_id}
        now = runtime.now()

        if request.action == "showcase_3d":
            base_url = os.getenv("ANNUAL_REPORT_BASE_URL", DEFAULT_WEB_BASE_URL)
            selected = resolve_3d_figurine(request.reason)
            fallback_text = format_3d_showcase_text(
                base_url=base_url,
                selected_slug=selected["slug"],
            )
            content = self._wrap_card_payload(
                build_3d_showcase_card(
                    base_url=base_url,
                    selected_slug=selected["slug"],
                ),
                runtime,
                banner_key="shop",
                platform=context.platform,
                fallback_text=fallback_text,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action == "shop":
            viewer_label = await runtime.resolve_milk_plan_label(
                context.chat_id, context.sender_id, context.sender_name
            )
            wallet = await runtime.run_blocking(
                runtime.store.get_milk_plan_wallet,
                context.sender_id,
                display_name=viewer_label,
                now=now,
            )
            fallback_text = format_milk_shop_text(
                viewer_name=viewer_label,
                balance_cents=wallet.total_available_cents,
            )
            content = self._wrap_card_payload(
                build_milk_shop_card(
                    viewer_name=viewer_label,
                    balance_cents=wallet.total_available_cents,
                ),
                runtime,
                banner_key="shop",
                platform=context.platform,
                fallback_text=fallback_text,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action in _SHOP_ACTION_TO_ITEM:
            buyer_label = await runtime.resolve_milk_plan_label(
                context.chat_id, context.sender_id, context.sender_name
            )
            payloads = await self._execute_milk_shop_buy(
                runtime,
                chat_id=context.chat_id,
                buyer_id=context.sender_id,
                buyer_name=buyer_label,
                item=_SHOP_ACTION_TO_ITEM[request.action],
                platform=context.platform,
            )
            return ResponsePlan(
                messages=tuple(MessageAction(content=p, options=options) for p in payloads),
                handled=True,
            )

        if request.action == "curse":
            caster_label = await runtime.resolve_milk_plan_label(
                context.chat_id, context.sender_id, context.sender_name
            )
            if request.target is None or not request.reason.strip():
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    "用法：@奶龙 赐黑称 @群友 搞笑黑称（2 小时有效，消耗 $25 奶币）"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            target_label = await runtime.resolve_milk_plan_label(
                context.chat_id, request.target.user_id, request.target.name
            )
            curse_res, c_status = await runtime.run_blocking(
                runtime.store.cast_milk_nick_curse,
                chat_id=context.chat_id,
                caster_id=context.sender_id,
                caster_name=caster_label,
                target_id=request.target.user_id,
                target_name=target_label,
                nickname=request.reason,
                price_cents=SHOP_PRICE_CURSE_CENTS,
                now=now,
            )
            if c_status == "self_target":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "别给自己花 $25 贴黑称啦，省下来买鸡腿吧！"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if c_status == "insufficient_balance" or curse_res is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": f"{caster_label}，临时黑称卡需要 $25.00 奶币，余额不够哦！"
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            fb = (
                f"🛡️ 反伤甲弹反！{curse_res.victim_name} 自己喜提黑称「{curse_res.nickname}」"
                f"（至 {curse_res.expires_clock}）"
                if curse_res.reflected
                else f"🎭 {curse_res.caster_name} 给 {curse_res.victim_name} "
                f"贴上 2 小时黑称「{curse_res.nickname}」！"
            )
            content = self._wrap_card_payload(
                build_milk_curse_card(
                    reflected=curse_res.reflected,
                    caster_name=curse_res.caster_name,
                    victim_name=curse_res.victim_name,
                    nickname=curse_res.nickname,
                    expires_clock=curse_res.expires_clock,
                    cost_cents=curse_res.cost_cents,
                    caster_remaining_cents=curse_res.caster_remaining_cents,
                ),
                runtime,
                banner_key="shop",
                platform=context.platform,
                fallback_text=fb,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action == "clear_curse":
            real_label, _ = await runtime.resolve_user_label(
                context.sender_id, context.sender_name
            )
            wallet, cl_status = await runtime.run_blocking(
                runtime.store.clear_milk_nick_curse,
                chat_id=context.chat_id,
                user_id=context.sender_id,
                user_name=real_label,
                price_cents=SHOP_PRICE_CLEAR_CURSE_CENTS,
                now=now,
            )
            if cl_status == "not_needed":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": f"{real_label}，你身上目前清清白白，没有黑称需要洗白哦！"
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if cl_status == "insufficient_balance" or wallet is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"{real_label}，洗白卡需要 $15.00 奶币，"
                                    "余额不足只能先顶着黑称了！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            fb = f"✨ 洗白成功！{real_label} 花了 $15.00 撕掉黑称，恢复原名！"
            content = self._wrap_card_payload(
                build_milk_shop_receipt_card(
                    buyer_name=real_label,
                    item_title="✨ 黑称洗白卡",
                    price_cents=SHOP_PRICE_CLEAR_CURSE_CENTS,
                    remaining_cents=wallet.total_available_cents,
                    next_tip="黑称已撕掉，奶家人清白已恢复！",
                ),
                runtime,
                banner_key="paid",
                platform=context.platform,
                fallback_text=fb,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action == "heist":
            robber_label = await runtime.resolve_milk_plan_label(
                context.chat_id, context.sender_id, context.sender_name
            )
            if request.target is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": "想打劫谁呀？请 @ 一位群友，例如：@奶龙 打劫 @张三"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            target_label = await runtime.resolve_milk_plan_label(
                context.chat_id, request.target.user_id, request.target.name
            )
            heist_res, h_status = await runtime.run_blocking(
                runtime.store.run_milk_heist,
                chat_id=context.chat_id,
                robber_id=context.sender_id,
                robber_name=robber_label,
                target_id=request.target.user_id,
                target_name=target_label,
                ticket_cents=SHOP_PRICE_HEIST_CENTS,
                now=now,
            )
            if h_status == "self_target":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": f"{robber_label}，左手抢右手没意思，换个群友打劫吧！"},
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if h_status == "cooldown":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"{robber_label}，奶蛙保安还在盯着你呢，"
                                    "打劫有 10 分钟冷却！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if h_status == "insufficient_balance":
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"{robber_label}，兜里连 $5.00 打劫门票都没有，"
                                    "先去攒点奶币吧！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if h_status == "target_broke" or heist_res is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"{target_label} 的兜比脸还干净（不足 $1.00），"
                                    "本龙都不忍心下手！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            fallback_text = (
                f"🍗 打劫得手！{heist_res.robber_name} 顺走 {heist_res.target_name} "
                f"${heist_res.transfer_cents / 100.0:.2f} 奶币！"
                if heist_res.succeeded
                else f"🐸 保安抓包！{heist_res.robber_name} 反赔 {heist_res.target_name} "
                f"${heist_res.transfer_cents / 100.0:.2f} 奶币！"
            )
            content = self._wrap_card_payload(
                build_milk_heist_card(
                    succeeded=heist_res.succeeded,
                    robber_name=heist_res.robber_name,
                    target_name=heist_res.target_name,
                    ticket_cents=heist_res.ticket_cents,
                    transfer_cents=heist_res.transfer_cents,
                    robber_remaining_cents=heist_res.robber_remaining_cents,
                    target_remaining_cents=heist_res.target_remaining_cents,
                    heist_id=heist_res.heist_id,
                    reflected_by_shield=heist_res.reflected_by_shield,
                ),
                runtime,
                banner_key="shop",
                platform=context.platform,
                fallback_text=fallback_text,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action == "megaphone":
            sender_label, _ = await runtime.resolve_user_label(
                context.sender_id, context.sender_name
            )
            shout = request.reason.strip()
            if not shout:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": "喊话内容不能为空哦，例如：@奶龙 喊话 今晚全群吃大鸡腿！"
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            wallet, sp_status = await runtime.run_blocking(
                runtime.store.spend_milk_plan,
                chat_id=context.chat_id,
                user_id=context.sender_id,
                user_name=sender_label,
                amount_cents=SHOP_PRICE_MEGAPHONE_CENTS,
                reason=f"奶家大喇叭:{shout[:20]}",
                now=now,
            )
            if sp_status != "ok" or wallet is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"{sender_label}，奶家大喇叭需要 $10.00 奶币，"
                                    "你的余额不够哦！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            voice_label = "奶蛙语音" if request.voice == "naiwa" else "奶龙语音"
            fallback_text = f"📢 【{sender_label}的奶家大喇叭】「{shout}」（消耗 $10.00 奶币）"
            if context.platform == "feishu":
                card_content = self._wrap_card_payload(
                    build_milk_megaphone_card(
                        sender_name=sender_label,
                        message=shout,
                        voice_label=voice_label,
                        remaining_cents=wallet.total_available_cents,
                    ),
                    runtime,
                    banner_key="shop",
                    platform=context.platform,
                    fallback_text=fallback_text,
                )
                sent_with_speech = await self._send_with_optional_speech(
                    runtime,
                    ResponseBundle(
                        message_id=context.message_id,
                        chat_id=context.chat_id,
                        user_id=context.sender_id,
                        text_content=card_content,
                        speech_text=shout,
                        voice=request.voice,
                        audio_source="opus",
                        options={},
                    ),
                )
                if sent_with_speech:
                    return ResponsePlan(handled=True)
                return ResponsePlan(
                    messages=(MessageAction(content=card_content, options={}),),
                    handled=True,
                )
            return ResponsePlan(
                messages=(MessageAction(content={"text": fallback_text}, options=options),),
                handled=True,
            )

        if request.action == "red_packet":
            sender_label, _ = await runtime.resolve_user_label(
                context.sender_id, context.sender_name
            )
            total_cents = request.units * 100
            packet, rp_status = await runtime.run_blocking(
                runtime.store.create_milk_red_packet,
                chat_id=context.chat_id,
                sender_id=context.sender_id,
                sender_name=sender_label,
                total_cents=total_cents,
                total_count=request.count,
                blessing=request.reason,
                now=now,
            )
            if rp_status == "insufficient_balance":
                wallet = await runtime.run_blocking(
                    runtime.store.get_milk_plan_wallet,
                    context.sender_id,
                    display_name=sender_label,
                    now=now,
                )
                avail_text = f"{wallet.total_available_cents / 100.0:.2f}"
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    f"{sender_label}，你的可用奶力只有 ${avail_text}，"
                                    f"发不出 ${request.units}.00 的红包哦！"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            if packet is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={
                                "text": (
                                    "红包参数不对，用法：发红包 [金额] [个数] [祝福语]"
                                    "（最多 20 个）。"
                                )
                            },
                            options=options,
                        ),
                    ),
                    handled=True,
                )
            fallback_text = format_milk_red_packet_text(
                sender_name=packet.sender_name,
                total_cents=packet.total_cents,
                total_count=packet.total_count,
                claimed_count=packet.claimed_count,
                blessing=packet.blessing,
            )
            content = self._wrap_card_payload(
                build_milk_red_packet_card(
                    packet_id=packet.packet_id,
                    sender_name=packet.sender_name,
                    total_cents=packet.total_cents,
                    remaining_cents=packet.remaining_cents,
                    total_count=packet.total_count,
                    claimed_count=packet.claimed_count,
                    blessing=packet.blessing,
                    status=packet.status,
                    claims=(),
                ),
                runtime,
                banner_key="red_packet",
                platform=context.platform,
                fallback_text=fallback_text,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action == "leaderboard":
            rows, vol_cents, tx_count = await runtime.run_blocking(
                runtime.store.milk_plan_leaderboard,
                context.chat_id,
                limit=10,
                now=now,
            )
            entries = [
                (
                    item.display_name,
                    round(item.total_available_cents / 100.0, 2),
                    round(item.booster_total_cents / 100.0, 2),
                    item.booster_count,
                )
                for item in rows
            ]
            monthly_volume = round(vol_cents / 100.0, 2)
            fallback_text = format_milk_plan_leaderboard_text(
                entries,
                monthly_volume=monthly_volume,
                monthly_tx_count=tx_count,
            )
            content = self._wrap_card_payload(
                build_milk_plan_leaderboard_card(
                    entries,
                    monthly_volume=monthly_volume,
                    monthly_tx_count=tx_count,
                    now=now,
                ),
                runtime,
                banner_key="usage",
                platform=context.platform,
                fallback_text=fallback_text,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.target is not None:
            target_id = request.target.user_id
            target_label = await runtime.resolve_milk_plan_label(
                context.chat_id, target_id, request.target.name
            )
        else:
            target_id = context.sender_id
            target_label = await runtime.resolve_milk_plan_label(
                context.chat_id, context.sender_id, context.sender_name
            )

        if request.action == "usage":
            wallet = await runtime.run_blocking(
                runtime.store.get_milk_plan_wallet,
                target_id,
                display_name=target_label,
                now=now,
            )
            quota = build_milk_plan_quota_from_wallet(
                owner_name=target_label,
                base_quota_cents=wallet.base_quota_cents,
                base_spent_cents=wallet.base_spent_cents,
                booster_total_cents=wallet.booster_total_cents,
                booster_spent_cents=wallet.booster_spent_cents,
                booster_count=wallet.booster_count,
                monthly_milk_images=wallet.monthly_milk_images,
                monthly_fortunes=wallet.monthly_fortunes,
                guess_wins=wallet.guess_wins,
                brawl_wins=wallet.brawl_wins,
                collection_count=wallet.collection_count,
                now=now,
            )
            fallback_text = format_milk_plan_usage_text(quota)
            content = self._wrap_card_payload(
                build_milk_plan_usage_card(quota, now=now, owner_id=target_id),
                runtime,
                banner_key="usage",
                platform=context.platform,
                fallback_text=fallback_text,
            )
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        if request.action == "quote":
            quote = calculate_milk_plan_quote(
                target_label,
                units=request.units,
                reason=request.reason,
                now=now,
            )
            fallback_text = format_milk_plan_quote_text(quote)
            if context.platform == "feishu":
                qr_img_key = await self._upload_milk_plan_qr_key(runtime)
                card = build_milk_plan_quote_card(quote, qr_img_key=qr_img_key)
                # 把受益人 user_id 也放进按钮回调，方便到账后给本人叠鸡腿加量包。
                for elem in card["body"]["elements"][-1]["columns"][0]["elements"]:
                    if elem.get("tag") == "button":
                        elem["behaviors"][0]["value"]["beneficiary_id"] = target_id
                content = self._wrap_card_payload(
                    card,
                    runtime,
                    banner_key="quote",
                    platform=context.platform,
                    fallback_text=fallback_text,
                )
            else:
                content = {"text": fallback_text}
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        # request.action == "paid"
        quote = calculate_milk_plan_quote(
            target_label,
            units=request.units,
            reason=request.reason,
            now=now,
        )
        payer_label, _ = await runtime.resolve_user_label(
            context.sender_id, context.sender_name
        )
        fallback_text = format_milk_plan_paid_text(
            beneficiary=target_label,
            payer_name=payer_label,
            units=quote.units,
            member_cny=quote.member_cny,
            reason=quote.reason,
        )
        content = self._wrap_card_payload(
            build_milk_plan_paid_card(
                beneficiary=target_label,
                payer_name=payer_label,
                units=quote.units,
                member_cny=quote.member_cny,
                reason=quote.reason,
                order_id=quote.order_id,
            ),
            runtime,
            banner_key="paid",
            platform=context.platform,
            fallback_text=fallback_text,
        )
        return ResponsePlan(
            messages=(MessageAction(content=content, options=options),),
            handled=True,
        )

    async def _handle_bomb_pass_card(
        self,
        event: Any,
        runtime: BotRuntime,
    ) -> None:
        bomb_id = str(event.value.get("bomb_id") or "").strip()
        passer_id = (event.operator_id or "").strip()
        if not bomb_id or not passer_id:
            return
        async with runtime.chat_lock(event.chat_id):
            passer_label = await runtime.resolve_milk_plan_label(
                event.chat_id, passer_id, None
            )
            b_res, b_status = await runtime.run_blocking(
                runtime.store.pass_milk_bomb,
                bomb_id=bomb_id,
                chat_id=event.chat_id,
                passer_id=passer_id,
                passer_name=passer_label,
            )
            if b_res is None or b_status not in {"passed", "exploded"}:
                return
            updated_bomb = build_milk_bomb_card(
                bomb_id=b_res.bomb_id,
                starter_name=b_res.starter_name,
                pass_count=b_res.pass_count,
                exploded=b_res.exploded,
                loser_name=b_res.passer_name if b_res.exploded else "",
                penalty_cents=b_res.penalty_cents,
                history=b_res.history,
            )
            wrapped_bomb = self._wrap_card_payload(
                updated_bomb,
                runtime,
                banner_key="red_packet",
            )
            upd = await runtime.update_card_message(event.message_id, wrapped_bomb)
            if not upd.success:
                LOGGER.warning("Failed to update milk bomb card: %s", upd.error)
            if b_res.exploded:
                boom_msg = (
                    f"💥 BOOM！{b_res.passer_name} 在第 {b_res.pass_count} 棒引爆了鸡腿炸弹，"
                    f"损失 ${b_res.penalty_cents / 100.0:.2f} 奶币已平分给前面安全传球的奶家人！"
                )
                sent = False
                if runtime.platform == "feishu":
                    sent = await self._send_with_optional_speech(
                        runtime,
                        ResponseBundle(
                            message_id=event.message_id,
                            chat_id=event.chat_id,
                            user_id=passer_id,
                            text_content={"text": boom_msg},
                            speech_text="哈哈哈哈哈哈哈哈！",
                            voice="naiwa",
                            audio_source="opus",
                            options={},
                        ),
                    )
                if not sent:
                    await runtime.send_message(event.chat_id, {"text": boom_msg}, None)

    async def _handle_shop_buy_card(
        self,
        event: Any,
        runtime: BotRuntime,
    ) -> None:
        item_key = str(event.value.get("item") or "").strip()
        buyer_id = (event.operator_id or "").strip()
        update_in_place = bool(event.value.get("update_in_place"))
        if not item_key or not buyer_id:
            return
        async with runtime.chat_lock(event.chat_id):
            buyer_label = await runtime.resolve_milk_plan_label(
                event.chat_id, buyer_id, None
            )
            payloads = await self._execute_milk_shop_buy(
                runtime,
                chat_id=event.chat_id,
                buyer_id=buyer_id,
                buyer_name=buyer_label,
                item=item_key,
                platform=runtime.platform,
            )
            send_opts = (
                None if runtime.platform == "feishu" else {"reply_to": event.message_id}
            )
            for idx, payload in enumerate(payloads):
                if (
                    idx == 0
                    and update_in_place
                    and runtime.platform == "feishu"
                    and "card" in payload
                ):
                    upd = await runtime.update_card_message(event.message_id, payload)
                    if not upd.success:
                        await runtime.send_message(event.chat_id, payload, send_opts)
                else:
                    await runtime.send_message(event.chat_id, payload, send_opts)

    async def _handle_red_packet_claim_card(
        self,
        event: Any,
        runtime: BotRuntime,
    ) -> None:
        packet_id = str(event.value.get("packet_id") or "").strip()
        claimer_id = (event.operator_id or "").strip()
        if not packet_id or not claimer_id:
            return
        async with runtime.chat_lock(event.chat_id):
            claimer_label, _ = await runtime.resolve_user_label(claimer_id, None)
            claim_res, claim_status = await runtime.run_blocking(
                runtime.store.claim_milk_red_packet,
                packet_id=packet_id,
                chat_id=event.chat_id,
                claimer_id=claimer_id,
                claimer_name=claimer_label,
            )
            if claim_res is None or claim_status not in {"claimed", "finished"}:
                return
            pkt = claim_res.packet
            claim_tuples = tuple(
                (c.claimer_hash, c.claimer_name, c.amount_cents) for c in pkt.claims
            )
            updated_card = build_milk_red_packet_card(
                packet_id=pkt.packet_id,
                sender_name=pkt.sender_name,
                total_cents=pkt.total_cents,
                remaining_cents=pkt.remaining_cents,
                total_count=pkt.total_count,
                claimed_count=pkt.claimed_count,
                blessing=pkt.blessing,
                status=pkt.status,
                claims=claim_tuples,
            )
            wrapped_rp = self._wrap_card_payload(
                updated_card,
                runtime,
                banner_key="red_packet",
            )
            upd = await runtime.update_card_message(event.message_id, wrapped_rp)
            if not upd.success:
                LOGGER.warning("Failed to update red packet card: %s", upd.error)
            if (
                claim_status == "finished"
                and claim_res.best_claim is not None
                and claim_res.worst_claim is not None
            ):
                roast_line = pick_red_packet_worst_roast(
                    packet_id=pkt.packet_id,
                    best_name=claim_res.best_claim.claimer_name,
                    worst_name=claim_res.worst_claim.claimer_name,
                    worst_cents=claim_res.worst_claim.amount_cents,
                )
                summary_msg = (
                    f"🧧 {pkt.sender_name} 的奶币红包已抢完！\n"
                    f"👑 今日吸奶王：{claim_res.best_claim.claimer_name}"
                    f"（${claim_res.best_claim.amount_cents / 100.0:.2f}）\n"
                    f"🐸 {roast_line}"
                )
                sent = False
                if runtime.platform == "feishu":
                    sent = await self._send_with_optional_speech(
                        runtime,
                        ResponseBundle(
                            message_id=event.message_id,
                            chat_id=event.chat_id,
                            user_id=claimer_id,
                            text_content={"text": summary_msg},
                            speech_text="哈哈哈哈哈哈哈哈！",
                            voice="naiwa",
                            audio_source="opus",
                            options={},
                        ),
                    )
                if not sent:
                    await runtime.send_message(event.chat_id, {"text": summary_msg}, None)

    async def _handle_quick_quote_card(
        self,
        event: Any,
        runtime: BotRuntime,
    ) -> None:
        beneficiary = str(event.value.get("beneficiary") or "奶龙").strip()
        beneficiary_id = str(event.value.get("beneficiary_id") or "").strip()
        try:
            units = max(1, int(event.value.get("units") or 10))
        except (TypeError, ValueError):
            units = 10
        now = runtime.now()
        quote = calculate_milk_plan_quote(
            beneficiary,
            units=units,
            reason="奶力补给投喂",
            now=now,
        )
        fallback_text = format_milk_plan_quote_text(quote)
        async with runtime.chat_lock(event.chat_id):
            if runtime.platform == "feishu":
                qr_img_key = await self._upload_milk_plan_qr_key(runtime)
                card = build_milk_plan_quote_card(quote, qr_img_key=qr_img_key)
                for elem in card["body"]["elements"][-1]["columns"][0]["elements"]:
                    if elem.get("tag") == "button":
                        elem["behaviors"][0]["value"]["beneficiary_id"] = beneficiary_id
                payload = self._wrap_card_payload(
                    card,
                    runtime,
                    banner_key="quote",
                    fallback_text=fallback_text,
                )
            else:
                payload = {"text": fallback_text}
            send_opts = (
                None if runtime.platform == "feishu" else {"reply_to": event.message_id}
            )
            await runtime.send_message(event.chat_id, payload, send_opts)

    async def _handle_pay_card(
        self,
        event: Any,
        runtime: BotRuntime,
    ) -> None:
        order_id = str(event.value.get("order_id") or "").strip()
        beneficiary = str(event.value.get("beneficiary") or "奶龙").strip()
        beneficiary_id = str(event.value.get("beneficiary_id") or "").strip()
        reason = str(event.value.get("reason") or "").strip()
        try:
            units = max(1, int(event.value.get("units") or 10))
        except (TypeError, ValueError):
            units = 10
        try:
            member_cny = float(event.value.get("member_cny") or 3.36)
        except (TypeError, ValueError):
            member_cny = 3.36
        payer_id = (event.operator_id or "").strip()
        async with runtime.chat_lock(event.chat_id):
            payer_label = "神秘奶家人"
            if payer_id:
                payer_label, _ = await runtime.resolve_user_label(payer_id, None)
            if payer_id and beneficiary_id:
                _, tx_status = await runtime.run_blocking(
                    runtime.store.transfer_milk_plan,
                    order_id=order_id,
                    chat_id=event.chat_id,
                    from_user_id=payer_id,
                    from_name=payer_label,
                    to_user_id=beneficiary_id,
                    to_name=beneficiary,
                    amount_cents=units * 100,
                    subsidy_cny_cents=round(member_cny * 100),
                    reason=reason,
                )
                if tx_status == "duplicate":
                    return
                if tx_status == "self_transfer":
                    await runtime.send_message(
                        event.chat_id,
                        {"text": f"{payer_label}，不能自己给自己投喂奶币哦，叫群友来爆米！"},
                        None,
                    )
                    return
                if tx_status == "insufficient_balance":
                    await runtime.send_message(
                        event.chat_id,
                        {
                            "text": (
                                f"{payer_label} 的奶力余额不足（需要 ${units}.00 奶币），"
                                "多发奶图/抽奶签涨活跃度或让群友投喂你吧！"
                            )
                        },
                        None,
                    )
                    return
            paid_card = build_milk_plan_paid_card(
                beneficiary=beneficiary,
                payer_name=payer_label,
                units=units,
                member_cny=member_cny,
                reason=reason,
                order_id=order_id,
            )
            wrapped_paid = self._wrap_card_payload(
                paid_card,
                runtime,
                banner_key="paid",
            )
            upd = await runtime.update_card_message(event.message_id, wrapped_paid)
            if not upd.success:
                LOGGER.warning("Failed to update milk plan paid card: %s", upd.error)
