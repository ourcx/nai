"""MilkPlanMod 单元测试：覆盖经济指令、小卖部道具、3D 展柜与全部卡片回调。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nailong_classifier.application.bot import MILK_PLAN_BANNERS
from nailong_classifier.application.card_actions import CardActionRegistry
from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.mods.milk_plan_mod import MilkPlanMod
from nailong_classifier.application.mods.registry import ModRegistry
from nailong_classifier.application.runtime import BotRuntime
from nailong_classifier.domain.milk_plan import (
    MILK_PLAN_PAY_ACTION,
    MILK_PLAN_QUICK_QUOTE_ACTION,
    MILK_RED_PACKET_CLAIM_ACTION,
)
from nailong_classifier.domain.milk_shop import (
    MILK_BOMB_PASS_ACTION,
    MILK_SHOP_BUY_ACTION,
)
from nailong_classifier.persistence.storage import LOCAL_TIMEZONE, BotStore


class _DummyDelivery:
    def __init__(self, *, update_ok: bool = True) -> None:
        self.update_ok = update_ok
        self.updated: list[tuple[str, Any]] = []
        self.sent: list[tuple[str, Any, Any]] = []

    async def update_card(self, message_id: str, payload: Any) -> Any:
        self.updated.append((message_id, payload))
        return SimpleNamespace(
            success=self.update_ok,
            error=None if self.update_ok else "mock_update_err",
        )

    async def send(self, chat_id: str, content: Any, options: Any = None) -> Any:
        self.sent.append((chat_id, content, options))
        return SimpleNamespace(success=True, error=None)


def _make_runtime(
    tmp_path: Path,
    *,
    platform: str = "feishu",
    now: datetime | None = None,
    delivery: _DummyDelivery | None = None,
    speech_dispatcher: Any = None,
    send_text_with_optional_speech: Any = None,
    extra_helpers: dict[str, Any] | None = None,
) -> tuple[BotRuntime, _DummyDelivery]:
    store = BotStore(tmp_path / "milk_plan_mod.sqlite")
    deliv = delivery or _DummyDelivery()
    fixed_now = now or datetime(2026, 12, 24, 15, 0, tzinfo=LOCAL_TIMEZONE)

    async def _resolve_user(user_id: str, fallback: str | None = None) -> tuple[str, str]:
        label = fallback or user_id.split(":")[-1]
        return label, label

    async def _resolve_milk_plan(
        chat_id: str, user_id: str, fallback: str | None = None
    ) -> str:
        curse = store.active_milk_nick_curse(chat_id, user_id, now=fixed_now)
        if curse:
            return curse
        label, _ = await _resolve_user(user_id, fallback)
        return label

    async def _upload_img(_data: bytes) -> str | None:
        return "img_mock_key"

    runtime = BotRuntime(
        store=store,
        delivery=deliv,
        channel=SimpleNamespace(scope=SimpleNamespace(platform=platform)),
        platform=platform,
        chat_message_locks={},
        banners=MILK_PLAN_BANNERS,
        resolve_user_label=_resolve_user,
        resolve_milk_plan_label=_resolve_milk_plan,
        upload_feishu_card_image=_upload_img,
        timezone=LOCAL_TIMEZONE,
        speech_dispatcher=speech_dispatcher,
        send_text_with_optional_speech=send_text_with_optional_speech,
        extra_helpers=dict(extra_helpers or {}),
    )
    runtime.now = lambda: fixed_now  # type: ignore[method-assign]
    return runtime, deliv


def _ctx(
    text: str,
    *,
    sender_id: str = "feishu:ou_alice",
    sender_name: str = "Alice",
    platform: str = "feishu",
    chat_id: str = "feishu:oc_econ",
    chat_type: str = "group",
    content_type: str = "text",
    mentioned_bot: bool = True,
    mentions: tuple[MentionRef, ...] = (),
) -> MessageContext:
    return MessageContext(
        platform=platform,
        chat_id=chat_id,
        chat_type=chat_type,
        message_id="msg_econ_1",
        sender_id=sender_id,
        sender_name=sender_name,
        content_type=content_type,
        text=text,
        mentioned_bot=mentioned_bot,
        mentions=mentions,
    )


def _card_event(
    value: dict[str, Any],
    *,
    operator_id: str = "feishu:ou_bob",
    chat_id: str = "feishu:oc_econ",
    message_id: str = "msg_card_1",
) -> Any:
    return SimpleNamespace(
        value=value,
        operator_id=operator_id,
        chat_id=chat_id,
        message_id=message_id,
    )


def test_mod_spec_and_registry_integration() -> None:
    mod = MilkPlanMod()
    assert mod.mod_id == "milk_plan"
    assert mod.category == "游戏"
    assert mod.priority == 9_832
    assert len(mod.help_entries) >= 4
    assert mod.ai_cues is not None
    assert "奶店" in mod.ai_cues.cues
    assert "3D手办" in mod.ai_cues.cues

    registry = ModRegistry([mod])
    help_text = registry.help_text_for_section("游戏")
    for keyword in (
        "查奶力",
        "投喂",
        "发红包",
        "奶店",
        "刮刮乐",
        "炸弹",
        "打劫",
        "反伤甲",
        "黑称",
        "3D手办",
    ):
        assert keyword in help_text

    catalog = registry.export_ai_catalog()
    assert len(catalog) == 1
    assert catalog[0]["mod_id"] == "milk_plan"

    card_reg = CardActionRegistry()
    registry.register_card_actions(card_reg)
    for action in (
        MILK_SHOP_BUY_ACTION,
        MILK_BOMB_PASS_ACTION,
        MILK_RED_PACKET_CLAIM_ACTION,
        MILK_PLAN_QUICK_QUOTE_ACTION,
        MILK_PLAN_PAY_ACTION,
    ):
        assert card_reg.has(action)


def test_matches_rules() -> None:
    mod = MilkPlanMod()
    assert mod.matches(_ctx("查奶力", mentioned_bot=True))
    assert not mod.matches(_ctx("查奶力", mentioned_bot=False, chat_type="group"))
    assert mod.matches(_ctx("查奶力", mentioned_bot=False, chat_type="p2p"))
    assert not mod.matches(_ctx("查奶力", content_type="image", mentioned_bot=True))
    assert not mod.matches(_ctx("今天天气不错", mentioned_bot=True))


def test_usage_leaderboard_quote_paid_and_3d_showcase(tmp_path: Path) -> None:
    async def _run() -> None:
        async def _fake_qr() -> str:
            return "img_qr_test_key"

        runtime, _ = _make_runtime(
            tmp_path,
            extra_helpers={"upload_milk_plan_qr_key": _fake_qr},
        )
        mod = MilkPlanMod()

        # usage (feishu)
        plan = await mod.handle(_ctx("查奶力"), runtime)
        assert plan.handled
        assert len(plan.messages) == 1
        assert "card" in plan.messages[0].content
        assert plan.messages[0].content["card_banner"] == MILK_PLAN_BANNERS["usage"]

        # usage (non-feishu fallback)
        plan_txt = await mod.handle(_ctx("查奶力", platform="qq"), runtime)
        assert plan_txt.handled
        assert "text" in plan_txt.messages[0].content
        assert plan_txt.messages[0].options == {"reply_to": "msg_econ_1"}

        # leaderboard
        lb_plan = await mod.handle(_ctx("奶力榜"), runtime)
        assert lb_plan.handled
        assert "card" in lb_plan.messages[0].content

        # quote injects beneficiary_id & uses QR helper
        bob = MentionRef(user_id="feishu:ou_bob", name="Bob")
        q_plan = await mod.handle(_ctx("投喂 @Bob 15 加急", mentions=(bob,)), runtime)
        assert q_plan.handled
        q_card = q_plan.messages[0].content["card"]
        buttons = [
            elem
            for elem in q_card["body"]["elements"][-1]["columns"][0]["elements"]
            if elem.get("tag") == "button"
        ]
        assert buttons and buttons[0]["behaviors"][0]["value"]["beneficiary_id"] == "feishu:ou_bob"

        # paid
        p_plan = await mod.handle(_ctx("已打款 @Bob 10", mentions=(bob,)), runtime)
        assert p_plan.handled
        assert p_plan.messages[0].content["card_banner"] == MILK_PLAN_BANNERS["paid"]

        # 3D showcase
        s3d_plan = await mod.handle(_ctx("3D手办 奶蛙"), runtime)
        assert s3d_plan.handled
        assert "card" in s3d_plan.messages[0].content

    asyncio.run(_run())


def test_shop_items_heist_curse_clear_curse_and_megaphone(tmp_path: Path) -> None:
    async def _run() -> None:
        spoken: list[Any] = []

        async def _fake_speech(bundle: Any) -> None:
            spoken.append(bundle)

        runtime, _ = _make_runtime(
            tmp_path,
            speech_dispatcher=object(),
            send_text_with_optional_speech=_fake_speech,
        )
        mod = MilkPlanMod()
        bob = MentionRef(user_id="feishu:ou_bob", name="Bob")

        # shop
        shop_plan = await mod.handle(_ctx("奶店"), runtime)
        assert shop_plan.handled and "card" in shop_plan.messages[0].content

        # scratch & bomb
        sc_plan = await mod.handle(_ctx("刮刮乐"), runtime)
        assert sc_plan.handled and len(sc_plan.messages) >= 1
        bomb_plan = await mod.handle(_ctx("丢炸弹"), runtime)
        assert bomb_plan.handled and "card" in bomb_plan.messages[0].content

        # shield + duplicate shield
        sh_plan = await mod.handle(_ctx("反伤甲"), runtime)
        assert sh_plan.handled and "card" in sh_plan.messages[0].content
        sh_dup = await mod.handle(_ctx("反伤甲"), runtime)
        assert "已经穿着奶蛙反伤甲" in sh_dup.messages[0].content["text"]

        # blind_box & rename not_needed
        bb_plan = await mod.handle(_ctx("买盲盒券"), runtime)
        assert "还没抽过盲盒" in bb_plan.messages[0].content["text"]
        rn_plan = await mod.handle(_ctx("买改名卡"), runtime)
        assert "没有改名冷却" in rn_plan.messages[0].content["text"]

        # heist missing target & self_target
        h_missing = await mod.handle(_ctx("打劫"), runtime)
        assert "想打劫谁" in h_missing.messages[0].content["text"]
        alice_ref = MentionRef(user_id="feishu:ou_alice", name="Alice")
        h_self = await mod.handle(_ctx("打劫 @Alice", mentions=(alice_ref,)), runtime)
        assert "左手抢右手" in h_self.messages[0].content["text"]

        # curse missing args & Bob curses shielded Alice -> reflected onto Bob!
        c_missing = await mod.handle(_ctx("赐黑称"), runtime)
        assert "用法" in c_missing.messages[0].content["text"]
        c_plan = await mod.handle(
            _ctx(
                "赐黑称 @Alice 荷叶保安",
                sender_id="feishu:ou_bob",
                sender_name="Bob",
                mentions=(alice_ref,),
            ),
            runtime,
        )
        assert c_plan.handled
        assert "反伤甲弹反" in c_plan.messages[0].content["fallback_text"]

        # Bob clears his reflected curse
        cl_plan = await mod.handle(
            _ctx("洗白", sender_id="feishu:ou_bob", sender_name="Bob"),
            runtime,
        )
        assert cl_plan.handled
        assert "洗白成功" in cl_plan.messages[0].content["fallback_text"]

        # Alice has no curse to clear
        cl_none = await mod.handle(_ctx("洗白"), runtime)
        assert "清清白白" in cl_none.messages[0].content["text"]

        # Megaphone with speech dispatcher
        mg_empty = await mod.handle(_ctx("喊话"), runtime)
        assert "不能为空" in mg_empty.messages[0].content["text"]
        mg_plan = await mod.handle(
            _ctx("奶蛙喊话 今晚吃大鸡腿", sender_id="feishu:ou_carol", sender_name="Carol"),
            runtime,
        )
        assert mg_plan.handled
        assert len(mg_plan.messages) == 0
        assert len(spoken) == 1
        assert spoken[0].voice == "naiwa"
        assert spoken[0].speech_text == "今晚吃大鸡腿"

        # Heist against Bob (ensure Bob has wallet)
        await mod.handle(_ctx("查奶力", sender_id="feishu:ou_bob", sender_name="Bob"), runtime)
        heist_plan = await mod.handle(
            _ctx("打劫 @Bob", sender_id="feishu:ou_carol", sender_name="Carol", mentions=(bob,)),
            runtime,
        )
        assert heist_plan.handled
        assert "card" in heist_plan.messages[0].content

    asyncio.run(_run())


def test_card_actions_shop_bomb_red_packet_quote_and_pay(tmp_path: Path) -> None:
    async def _run() -> None:
        runtime, delivery = _make_runtime(tmp_path)
        mod = MilkPlanMod()
        card_reg = CardActionRegistry()
        ModRegistry([mod]).register_card_actions(card_reg)

        # 1. MILK_SHOP_BUY_ACTION with update_in_place=True
        handled = await card_reg.dispatch(
            _card_event(
                {"action": MILK_SHOP_BUY_ACTION, "item": "shield", "update_in_place": True},
                operator_id="feishu:ou_alice",
            ),
            runtime,
        )
        assert handled
        assert len(delivery.updated) == 1

        # 2. MILK_BOMB_PASS_ACTION
        bomb_id, status = runtime.store.create_milk_bomb(
            chat_id="feishu:oc_econ",
            starter_id="feishu:ou_alice",
            starter_name="Alice",
            now=runtime.now(),
        )
        assert status == "ok" and bomb_id is not None
        handled = await card_reg.dispatch(
            _card_event(
                {"action": MILK_BOMB_PASS_ACTION, "bomb_id": bomb_id},
                operator_id="feishu:ou_bob",
            ),
            runtime,
        )
        assert handled
        assert len(delivery.updated) == 2

        # 3. MILK_RED_PACKET_CLAIM_ACTION (2-person packet -> finished summary sent)
        rp_plan = await mod.handle(
            _ctx("发红包 10 2 恭喜发财", sender_id="feishu:ou_carol", sender_name="Carol"),
            runtime,
        )
        assert rp_plan.handled
        rp_card = rp_plan.messages[0].content["card"]
        # Extract packet_id from claim button
        packet_id = None
        for elem in rp_card["body"]["elements"]:
            if elem.get("tag") == "column_set":
                for col in elem.get("columns", []):
                    for sub in col.get("elements", []):
                        if sub.get("tag") == "button":
                            packet_id = sub["behaviors"][0]["value"].get("packet_id")
        assert packet_id
        sent_before = len(delivery.sent)
        handled = await card_reg.dispatch(
            _card_event(
                {"action": MILK_RED_PACKET_CLAIM_ACTION, "packet_id": packet_id},
                operator_id="feishu:ou_dave",
            ),
            runtime,
        )
        assert handled
        handled = await card_reg.dispatch(
            _card_event(
                {"action": MILK_RED_PACKET_CLAIM_ACTION, "packet_id": packet_id},
                operator_id="feishu:ou_eve",
            ),
            runtime,
        )
        assert handled
        assert len(delivery.sent) == sent_before + 1
        assert "奶币红包已抢完" in delivery.sent[-1][1]["text"]

        # 4. MILK_PLAN_QUICK_QUOTE_ACTION
        sent_before = len(delivery.sent)
        handled = await card_reg.dispatch(
            _card_event(
                {
                    "action": MILK_PLAN_QUICK_QUOTE_ACTION,
                    "beneficiary": "Bob",
                    "beneficiary_id": "feishu:ou_bob",
                    "units": 12,
                },
                operator_id="feishu:ou_alice",
            ),
            runtime,
        )
        assert handled
        assert len(delivery.sent) == sent_before + 1
        assert "card" in delivery.sent[-1][1]

        # 5. MILK_PLAN_PAY_ACTION (self_transfer blocked, then valid transfer succeeds)
        sent_before = len(delivery.sent)
        await card_reg.dispatch(
            _card_event(
                {
                    "action": MILK_PLAN_PAY_ACTION,
                    "order_id": "ORD-SELF-1",
                    "beneficiary": "Bob",
                    "beneficiary_id": "feishu:ou_bob",
                    "units": 5,
                    "member_cny": 1.68,
                },
                operator_id="feishu:ou_bob",
            ),
            runtime,
        )
        assert len(delivery.sent) == sent_before + 1
        assert "不能自己给自己投喂" in delivery.sent[-1][1]["text"]

        updated_before = len(delivery.updated)
        await card_reg.dispatch(
            _card_event(
                {
                    "action": MILK_PLAN_PAY_ACTION,
                    "order_id": "ORD-PAY-1",
                    "beneficiary": "Bob",
                    "beneficiary_id": "feishu:ou_bob",
                    "units": 5,
                    "member_cny": 1.68,
                    "reason": "加鸡腿",
                },
                operator_id="feishu:ou_dave",
            ),
            runtime,
        )
        assert len(delivery.updated) == updated_before + 1
        assert delivery.updated[-1][1]["card_banner"] == MILK_PLAN_BANNERS["paid"]

    asyncio.run(_run())
