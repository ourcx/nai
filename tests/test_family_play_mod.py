from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nailong_classifier.adapters.base import CardAction, IdentityScope, SendResult
from nailong_classifier.application.card_actions import CardActionRegistry
from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.mods import ModRegistry
from nailong_classifier.application.mods.family_play_mod import (
    FREE_KINSHIP_ACCEPT_ACTION,
    FREE_KINSHIP_CANCEL_ACTION,
    FREE_KINSHIP_REJECT_ACTION,
    HATCH_MILK_EGG_ACTION,
    SILHOUETTE_GUESS_FIELD,
    SILHOUETTE_NEXT_ACTION,
    SILHOUETTE_REVEAL_ACTION,
    FamilyAlbumMod,
    FamilyBlindBoxMod,
    FamilyEasterEggMod,
    FreeKinshipMod,
    HallOfFameMod,
    MilkBrawlMod,
    SilhouetteGuessMod,
)
from nailong_classifier.application.runtime import BotRuntime
from nailong_classifier.persistence.storage import LOCAL_TIMEZONE, BotStore


class _FakeDelivery:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []
        self.updated: list[tuple[str, dict[str, Any]]] = []
        self._seq = 0

    async def send(
        self,
        chat_id: str,
        content: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> SendResult:
        self._seq += 1
        self.sent.append((chat_id, dict(content), dict(options) if options else None))
        return SendResult(True, message_id=f"om_msg_{self._seq}")

    async def update_card(
        self,
        message_id: str,
        card_payload: dict[str, Any],
    ) -> SendResult:
        self.updated.append((message_id, dict(card_payload)))
        return SendResult(True, message_id=message_id)


class _FakeChannel:
    def __init__(self, platform: str = "feishu") -> None:
        self.scope = IdentityScope(platform=platform, instance_id="inst-test")
        self.dm_sent: list[tuple[str, dict[str, Any]]] = []
        self.quoted_payload: dict[str, Any] | None = None

    async def send_to_user(self, open_id: str, payload: dict[str, Any]) -> SendResult:
        self.dm_sent.append((open_id, dict(payload)))
        return SendResult(True, message_id=f"om_dm_{len(self.dm_sent)}")

    async def upload_card_image(self, path: Path, *, cache_key: str) -> str:
        _ = (path, cache_key)
        return "img_portrait_key"

    async def resolve_quoted_message(self, message: Any) -> dict[str, Any] | None:
        _ = message
        return self.quoted_payload


def _make_runtime(
    tmp_path: Path,
    *,
    platform: str = "feishu",
    now_dt: datetime | None = None,
    extra_helpers: dict[str, Any] | None = None,
) -> tuple[BotRuntime, BotStore, _FakeDelivery, _FakeChannel]:
    store = BotStore(tmp_path)
    delivery = _FakeDelivery()
    channel = _FakeChannel(platform=platform)
    u1 = channel.scope.key("user", "ou_1")
    u2 = channel.scope.key("user", "ou_2")
    u3 = channel.scope.key("user", "ou_3")
    names = {
        "u1": ("奶小明", "小明"),
        "u2": ("奶小红", "小红"),
        "u3": ("奶小刚", "小刚"),
        u1: ("奶小明", "小明"),
        u2: ("奶小红", "小红"),
        u3: ("奶小刚", "小刚"),
    }

    async def _resolve_user_label(user_id: str, fallback: str | None = None) -> tuple[str, str]:
        if user_id in names:
            return names[user_id]
        label = fallback or user_id
        return (label, label)

    async def _resolve_milk_plan_label(
        chat_id: str,
        user_id: str,
        fallback: str | None = None,
    ) -> str:
        _ = chat_id
        return (await _resolve_user_label(user_id, fallback))[0]

    async def _upload_feishu_card_image(data: bytes) -> str | None:
        _ = data
        return "img_card_key"

    runtime = BotRuntime(
        store=store,
        delivery=delivery,
        channel=channel,
        platform=platform,
        chat_message_locks={},
        banners={},
        resolve_user_label=_resolve_user_label,
        resolve_milk_plan_label=_resolve_milk_plan_label,
        upload_feishu_card_image=_upload_feishu_card_image,
        timezone=LOCAL_TIMEZONE,
        extra_helpers=dict(extra_helpers or {}),
    )
    if now_dt is not None:
        runtime.now = lambda: now_dt  # type: ignore[method-assign]
    return runtime, store, delivery, channel


def _ctx(
    text: str,
    *,
    platform: str = "feishu",
    chat_id: str = "chat-1",
    chat_type: str = "group",
    sender_id: str = "u1",
    sender_name: str = "小明",
    mentioned_bot: bool = True,
    mentions: tuple[MentionRef, ...] = (),
    reply_to_message_id: str | None = None,
    message_id: str = "m1",
) -> MessageContext:
    return MessageContext(
        platform=platform,
        message_id=message_id,
        chat_id=chat_id,
        sender_id=sender_id,
        sender_name=sender_name,
        text=text,
        chat_type=chat_type,
        mentioned_bot=mentioned_bot,
        mentions=mentions,
        reply_to_message_id=reply_to_message_id,
    )


def test_family_play_mods_specs_priorities_and_registry() -> None:
    mods = (
        FamilyEasterEggMod(),
        FreeKinshipMod(),
        FamilyAlbumMod(),
        FamilyBlindBoxMod(),
        SilhouetteGuessMod(),
        MilkBrawlMod(),
        HallOfFameMod(),
    )
    registry = ModRegistry(mods)
    ordered_ids = [m.mod_id for m in registry.mods()]
    assert ordered_ids == [
        "milk_family_easter_egg",
        "free_milk_kinship",
        "milk_family_album",
        "milk_family_blind_box",
        "silhouette_guess",
        "milk_brawl",
        "hall_of_fame",
    ]
    assert [m.priority for m in registry.mods()] == [
        9_974,
        9_973,
        9_972,
        9_970,
        9_968,
        9_966,
        9_964,
    ]
    assert registry.get("hall_of_fame").category == "创作"  # type: ignore[union-attr]
    for mod in mods:
        assert mod.help_entries
        assert mod.ai_cues is not None and mod.ai_cues.cues

    catalog = registry.export_ai_catalog()
    assert len(catalog) == 7

    card_registry = CardActionRegistry()
    registry.register_card_actions(card_registry)
    for action in (
        FREE_KINSHIP_ACCEPT_ACTION,
        FREE_KINSHIP_REJECT_ACTION,
        FREE_KINSHIP_CANCEL_ACTION,
        HATCH_MILK_EGG_ACTION,
        SILHOUETTE_GUESS_FIELD,
        SILHOUETTE_REVEAL_ACTION,
        SILHOUETTE_NEXT_ACTION,
    ):
        assert card_registry.has(action)


def test_family_easter_egg_mod_unlock_and_repeat(tmp_path: Path) -> None:
    runtime, _, delivery, _ = _make_runtime(tmp_path)
    mod = FamilyEasterEggMod()

    assert mod.matches(_ctx("奶露营灯"))
    assert not mod.matches(_ctx("奶露营灯", mentioned_bot=False))
    assert not mod.matches(_ctx("大乱斗 @小红 奶露营灯"))

    plan1 = asyncio.run(mod.handle(_ctx("奶露营灯"), runtime))
    assert plan1.handled
    assert len(delivery.sent) == 1
    assert "全群首位发现彩蛋" in delivery.sent[0][1]["fallback_text"]

    plan2 = asyncio.run(mod.handle(_ctx("奶露营灯"), runtime))
    assert plan2.handled
    assert "已经解锁过" in delivery.sent[1][1]["fallback_text"]


def test_free_kinship_propose_accept_egg_hatch_and_dissolve(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 20, 12, 0, 0, tzinfo=LOCAL_TIMEZONE)
    runtime, store, delivery, channel = _make_runtime(tmp_path, now_dt=t0)
    mod = FreeKinshipMod()
    card_registry = CardActionRegistry()
    ModRegistry((mod,)).register_card_actions(card_registry)

    u1 = channel.scope.key("user", "ou_1")
    u2 = channel.scope.key("user", "ou_2")
    propose_ctx = _ctx(
        "结奶亲 @小红",
        sender_id=u1,
        mentions=(MentionRef(user_id=u2, name="小红", is_bot=False),),
    )
    assert mod.matches(propose_ctx)
    plan = asyncio.run(mod.handle(propose_ctx, runtime))
    assert plan.handled
    assert len(delivery.sent) == 1
    proposal_card = delivery.sent[0][1]["card"]
    assert proposal_card["header"]["title"]["content"] == "1v1 自由结奶亲"
    # Proposer receives DM with cancel button
    assert len(channel.dm_sent) == 1

    bond = store.active_free_kinship_for_user(user_id=u1, chat_id="chat-1")
    assert bond is None  # still pending

    # Accept via card action
    accept_event = CardAction(
        message_id="om_msg_1",
        chat_id="chat-1",
        operator_id=u2,
        value={"action": FREE_KINSHIP_ACCEPT_ACTION, "bond_id": 1},
    )
    dispatched = asyncio.run(card_registry.dispatch(accept_event, runtime))
    assert dispatched
    assert len(delivery.updated) == 1
    assert "奶亲礼成" in delivery.updated[0][1]["card"]["header"]["title"]["content"]

    active_bond = store.active_free_kinship_for_user(user_id=u1, chat_id="chat-1")
    assert active_bond is not None

    # Advance 25 hours so egg matures, check via "孵奶蛋" in p2p
    runtime.now = lambda: datetime.now(LOCAL_TIMEZONE) + timedelta(hours=25)  # type: ignore[method-assign]
    egg_ctx = _ctx("孵奶蛋", chat_type="p2p", sender_id=u1, mentioned_bot=False)
    assert mod.matches(egg_ctx)
    egg_plan = asyncio.run(mod.handle(egg_ctx, runtime))
    assert egg_plan.handled
    assert "奶蛋已成熟" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]

    eggs = store.ready_milk_eggs_for_user(user_id=u1, chat_id=None)
    assert len(eggs) == 1
    hatch_event = CardAction(
        message_id="om_msg_2",
        chat_id="chat-1",
        operator_id=u1,
        value={"action": HATCH_MILK_EGG_ACTION, "egg_id": eggs[0].id},
    )
    assert asyncio.run(card_registry.dispatch(hatch_event, runtime))
    assert "孵出了" in delivery.updated[-1][1]["card"]["header"]["title"]["content"]

    # Dissolve
    dissolve_plan = asyncio.run(mod.handle(_ctx("断奶亲", sender_id=u1), runtime))
    assert dissolve_plan.handled
    assert "和离书" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]
    assert store.active_free_kinship_for_user(user_id=u1, chat_id="chat-1") is None


def test_free_kinship_cancel_and_reject_card_actions(tmp_path: Path) -> None:
    runtime, _, delivery, _ = _make_runtime(tmp_path)
    mod = FreeKinshipMod()
    card_registry = CardActionRegistry()
    ModRegistry((mod,)).register_card_actions(card_registry)

    propose_ctx = _ctx(
        "结奶亲 @小红",
        mentions=(MentionRef(user_id="u2", name="小红", is_bot=False),),
    )
    asyncio.run(mod.handle(propose_ctx, runtime))
    cancel_event = CardAction(
        message_id="om_dm_1",
        chat_id="chat-1",
        operator_id="u1",
        value={"action": FREE_KINSHIP_CANCEL_ACTION, "bond_id": 1},
    )
    assert asyncio.run(card_registry.dispatch(cancel_event, runtime))
    assert "求亲已撤回" in delivery.updated[0][1]["card"]["header"]["title"]["content"]

    # Propose again and reject
    asyncio.run(mod.handle(propose_ctx, runtime))
    reject_event = CardAction(
        message_id="om_msg_2",
        chat_id="chat-1",
        operator_id="u2",
        value={"action": FREE_KINSHIP_REJECT_ACTION, "bond_id": 2},
    )
    assert asyncio.run(card_registry.dispatch(reject_event, runtime))
    assert "好人卡已签收" in delivery.updated[-1][1]["card"]["header"]["title"]["content"]


def test_family_blind_box_and_album_and_gift(tmp_path: Path) -> None:
    runtime, store, delivery, _ = _make_runtime(tmp_path)
    box_mod = FamilyBlindBoxMod()
    album_mod = FamilyAlbumMod()

    assert box_mod.matches(_ctx("奶家族盲盒"))
    assert asyncio.run(box_mod.handle(_ctx("奶家族盲盒"), runtime)).handled
    assert "奶家族盲盒开箱" in delivery.sent[-1][1]["fallback_text"]

    # Second draw same day is blocked
    assert asyncio.run(box_mod.handle(_ctx("奶家族盲盒"), runtime)).handled
    assert "今天已经开过奶家族盲盒啦" in delivery.sent[-1][1]["fallback_text"]

    # Album wall & leaderboard
    assert album_mod.matches(_ctx("奶家族图鉴"))
    assert asyncio.run(album_mod.handle(_ctx("奶家族图鉴"), runtime)).handled
    assert "奶家族图鉴收集册" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]

    assert album_mod.matches(_ctx("图鉴榜"))
    assert asyncio.run(album_mod.handle(_ctx("图鉴榜"), runtime)).handled
    assert "奶家族图鉴榜" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]

    # Gift duplicate character
    store.record_milk_family_unlock(
        chat_id="chat-1", user_id="u1", character="奶水豚", display_name="奶小明",
    )
    store.record_milk_family_unlock(
        chat_id="chat-1", user_id="u1", character="奶水豚", display_name="奶小明",
    )
    gift_ctx = _ctx(
        "送盲盒 @小红 奶水豚",
        mentions=(MentionRef(user_id="u2", name="小红", is_bot=False),),
    )
    assert album_mod.matches(gift_ctx)
    assert asyncio.run(album_mod.handle(gift_ctx, runtime)).handled
    assert "送给了 奶小红" in delivery.sent[-1][1]["text"]


def test_silhouette_guess_card_submit_and_reveal(tmp_path: Path) -> None:
    runtime, store, delivery, _ = _make_runtime(tmp_path)
    mod = SilhouetteGuessMod(store=store)

    assert mod.matches(_ctx("猜剪影"))
    assert asyncio.run(mod.handle(_ctx("猜剪影"), runtime)).handled
    assert len(delivery.sent) == 1
    card_msg_id = "om_msg_1"

    round_ = store.open_silhouette_round(chat_id="chat-1")
    assert round_ is not None
    answer = round_.character

    # Wrong guess updates card in place
    wrong_event = CardAction(
        message_id=card_msg_id,
        chat_id="chat-1",
        operator_id="u2",
        value={},
        form_value={SILHOUETTE_GUESS_FIELD: "不存在的角色xyz"},
    )
    asyncio.run(mod.handle_submit_card(wrong_event, runtime))
    assert len(delivery.updated) == 1
    assert "没找到这位" in str(delivery.updated[-1][1])

    # Correct guess solves round & posts congratulatory text
    win_event = CardAction(
        message_id=card_msg_id,
        chat_id="chat-1",
        operator_id="u2",
        value={},
        form_value={SILHOUETTE_GUESS_FIELD: answer},
    )
    asyncio.run(mod.handle_submit_card(win_event, runtime))
    assert "已答出" in delivery.updated[-1][1]["header"]["title"]["content"]
    assert "抢答对了" in delivery.sent[-1][1]["text"]

    # Leaderboard
    assert asyncio.run(mod.handle(_ctx("剪影榜"), runtime)).handled
    assert "剪影猜猜看榜" in delivery.sent[-1][1]["text"]


def test_silhouette_guess_non_feishu_text_guess_and_reveal(tmp_path: Path) -> None:
    runtime, store, delivery, _ = _make_runtime(tmp_path, platform="qq")
    mod = SilhouetteGuessMod(store=store)

    assert asyncio.run(mod.handle(_ctx("猜剪影", platform="qq"), runtime)).handled
    round_ = store.open_silhouette_round(chat_id="chat-1")
    assert round_ is not None

    guess_ctx = _ctx(round_.character, platform="qq", mentioned_bot=False, sender_id="u2")
    assert mod.matches(guess_ctx)
    assert asyncio.run(mod.handle(guess_ctx, runtime)).handled
    assert "抢答对了" in delivery.sent[-1][1]["caption"]

    # Reset cooldown and start another round to test reveal
    mod._silhouette_last_start_at.clear()
    assert asyncio.run(mod.handle(_ctx("猜剪影", platform="qq"), runtime)).handled
    assert asyncio.run(mod.handle(_ctx("公布剪影答案", platform="qq"), runtime)).handled
    assert "答案揭晓" in delivery.sent[-1][1]["caption"]


def test_milk_brawl_mod_and_cooldown_and_board(tmp_path: Path) -> None:
    runtime, _, delivery, _ = _make_runtime(tmp_path)
    mod = MilkBrawlMod()

    brawl_ctx = _ctx(
        "大乱斗 @小红 奶水豚",
        mentions=(MentionRef(user_id="u2", name="小红", is_bot=False),),
    )
    assert mod.matches(brawl_ctx)
    assert asyncio.run(mod.handle(brawl_ctx, runtime)).handled
    assert "奶家族大乱斗" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]
    assert "奶水豚" in delivery.sent[-1][1]["fallback_text"]

    # Cooldown kicks in immediately
    assert asyncio.run(mod.handle(brawl_ctx, runtime)).handled
    assert "气喘吁吁" in delivery.sent[-1][1]["text"]

    # Leaderboard
    assert mod.matches(_ctx("鸡腿榜"))
    assert asyncio.run(mod.handle(_ctx("鸡腿榜"), runtime)).handled
    assert "鸡腿富豪榜" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]


def test_hall_of_fame_mod_enshrine_random_and_board(tmp_path: Path) -> None:
    runtime, _, delivery, channel = _make_runtime(tmp_path)
    mod = HallOfFameMod()

    # Inline enshrine
    enshrine_ctx = _ctx(
        "入典 @小红 今天绝对不加班",
        mentions=(MentionRef(user_id="u2", name="小红", is_bot=False),),
    )
    assert mod.matches(enshrine_ctx)
    assert asyncio.run(mod.handle(enshrine_ctx, runtime)).handled
    assert "已永久入典" in delivery.sent[-1][1]["caption"]
    assert "今天绝对不加班" in delivery.sent[-1][1]["caption"]

    # Quoted enshrine
    channel.quoted_payload = {
        "text": "这行代码绝对没有 bug",
        "message_id": "m_quoted",
        "sender_id": "u3",
    }
    quoted_ctx = _ctx("入典", reply_to_message_id="m_quoted")
    assert asyncio.run(mod.handle(quoted_ctx, runtime)).handled
    assert "这行代码绝对没有 bug" in delivery.sent[-1][1]["caption"]

    # Random playback
    assert mod.matches(_ctx("随机入典"))
    assert asyncio.run(mod.handle(_ctx("随机入典"), runtime)).handled
    assert "群聊黑历史回放" in delivery.sent[-1][1]["caption"]

    # Board
    assert mod.matches(_ctx("入典榜"))
    assert asyncio.run(mod.handle(_ctx("入典榜"), runtime)).handled
    assert "本群奶家典中典" in delivery.sent[-1][1]["card"]["header"]["title"]["content"]
