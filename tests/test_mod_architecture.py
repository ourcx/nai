"""Mod SDK、BotRuntime、CardActionRegistry、mention_utils 与 ChristmasMod 架构测试。"""

from __future__ import annotations

import asyncio
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nailong_classifier.application.bot import MILK_PLAN_BANNERS, format_help_message
from nailong_classifier.application.card_actions import CardActionRegistry
from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.mention_utils import (
    extract_target_mentions,
    strip_all_mentions,
)
from nailong_classifier.application.mods import (
    BaseBotMod,
    BotMod,
    ChristmasMod,
    ModAITool,
    ModHelpEntry,
    ModRegistry,
    ModSpec,
    build_default_mod_registry,
)
from nailong_classifier.application.response import MessageAction, ResponsePlan
from nailong_classifier.application.router import FeatureRegistry, FeatureRouter
from nailong_classifier.application.runtime import BotRuntime
from nailong_classifier.domain.christmas_event import (
    CHRISTMAS_APPLE_BITE_ACTION,
    CHRISTMAS_EVENT_FORCE_ENV,
    CHRISTMAS_STOCKING_OPEN_ACTION,
)
from nailong_classifier.persistence.storage import LOCAL_TIMEZONE, BotStore


class _DummyDelivery:
    def __init__(self, *, update_ok: bool = True) -> None:
        self.update_ok = update_ok
        self.updated: list[tuple[str, Any]] = []
        self.sent: list[tuple[str, Any, Any]] = []

    async def update_card(self, message_id: str, payload: Any) -> Any:
        self.updated.append((message_id, payload))
        return SimpleNamespace(success=self.update_ok, error=None if self.update_ok else "mock_err")

    async def send(self, chat_id: str, content: Any, options: Any = None) -> Any:
        self.sent.append((chat_id, content, options))
        return SimpleNamespace(success=True, error=None)


def _make_runtime(
    tmp_path: Path,
    *,
    platform: str = "feishu",
    now: datetime | None = None,
    delivery: _DummyDelivery | None = None,
) -> tuple[BotRuntime, _DummyDelivery]:
    store = BotStore(tmp_path / "mod_test.sqlite")
    deliv = delivery or _DummyDelivery()

    async def _resolve_user(user_id: str, fallback: str | None = None) -> tuple[str, str]:
        label = fallback or user_id
        return label, label

    async def _resolve_milk_plan(
        _chat_id: str, user_id: str, fallback: str | None = None
    ) -> str:
        return fallback or user_id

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
    )
    if now is not None:
        runtime.now = lambda: now  # type: ignore[method-assign]
    return runtime, deliv


def _ctx(
    text: str,
    *,
    sender_id: str = "u_alice",
    sender_name: str = "Alice",
    platform: str = "feishu",
    mentioned_bot: bool = True,
    mentions: tuple[MentionRef, ...] = (),
) -> MessageContext:
    return MessageContext(
        platform=platform,
        chat_id="chat_mod",
        chat_type="group",
        message_id="msg_mod_1",
        sender_id=sender_id,
        sender_name=sender_name,
        content_type="text",
        text=text,
        mentioned_bot=mentioned_bot,
        mentions=mentions,
    )


class _SampleMod(BaseBotMod):
    def __init__(
        self,
        mod_id: str,
        *,
        category: str = "游戏",
        priority: int = 10_000,
        active: bool = True,
    ) -> None:
        self.spec = ModSpec(
            mod_id=mod_id,
            name=f"测试玩法-{mod_id}",
            category=category,
            priority=priority,
            help_entries=(
                ModHelpEntry(
                    command=f"测试指令-{mod_id}",
                    description=f"这是 {mod_id} 的自动帮助说明",
                    examples=(f"测试指令-{mod_id}",),
                    is_active=lambda _now: active,
                ),
            ),
            ai_cues=ModAITool(
                cues=(f"关键词-{mod_id}",),
                description=f"触发 {mod_id}",
                example=f"测试指令-{mod_id}",
                is_active=lambda _now: active,
            ),
        )
        self.card_calls: list[Any] = []

    @property
    def card_actions(self):
        return {f"action_{self.mod_id}": self._on_card}

    async def _on_card(self, event: Any, _runtime: BotRuntime) -> None:
        self.card_calls.append(event)

    def matches(self, context: MessageContext) -> bool:
        return context.text.strip() == f"测试指令-{self.mod_id}"

    async def handle(self, context: MessageContext, runtime: BotRuntime) -> ResponsePlan:
        return ResponsePlan(
            messages=(
                MessageAction(content={"text": f"handled:{self.mod_id}:{runtime.platform}"}),
            ),
            handled=True,
        )


def test_mod_registry_registration_priority_help_and_ai_catalog(tmp_path: Path) -> None:
    registry = ModRegistry()
    low = _SampleMod("low_mod", priority=100)
    high = _SampleMod("high_mod", priority=500)
    inactive = _SampleMod("inactive_mod", priority=900, active=False)

    assert isinstance(low, BotMod)
    registry.register(low)
    registry.register(high)
    registry.register(inactive)

    # 重复注册拒绝
    with pytest.raises(ValueError, match="Duplicate mod_id"):
        registry.register(_SampleMod("low_mod"))

    # 按优先级降序排列
    assert [m.mod_id for m in registry.mods()] == ["inactive_mod", "high_mod", "low_mod"]
    assert registry.get("high_mod") is high

    # 自动帮助过滤未激活的 Mod
    blocks = registry.help_entries_for_section("游戏")
    assert len(blocks) == 2
    assert "测试指令-high_mod" in blocks[0]
    assert "测试指令-low_mod" in blocks[1]
    assert all("inactive_mod" not in b for b in blocks)

    # AI 目录导出过滤未激活 Mod 并保持标准 schema
    catalog = registry.export_ai_catalog()
    assert [item["mod_id"] for item in catalog] == ["high_mod", "low_mod"]
    assert catalog[0] == {
        "mod_id": "high_mod",
        "name": "测试玩法-high_mod",
        "category": "游戏",
        "cues": ["关键词-high_mod"],
        "description": "触发 high_mod",
        "example": "测试指令-high_mod",
    }

    # FeatureRouter 集成
    runtime, _ = _make_runtime(tmp_path)
    router = FeatureRouter(FeatureRegistry(registry.to_feature_handlers(runtime)))
    plan = asyncio.run(router.route(_ctx("测试指令-high_mod")))
    assert plan.handled is True
    assert plan.messages[0].content == {"text": "handled:high_mod:feishu"}


def test_auto_help_injection_and_seasonal_visibility(monkeypatch) -> None:
    monkeypatch.delenv(CHRISTMAS_EVENT_FORCE_ENV, raising=False)
    registry = build_default_mod_registry()
    registry.register(_SampleMod("always_on", category="游戏", priority=5_000, active=True))

    # 圣诞窗口内（12/25）：自动注入圣诞特别篇与自定义 Mod
    in_season = datetime(2026, 12, 25, 12, 0, tzinfo=LOCAL_TIMEZONE)
    help_in = format_help_message(
        time(21, 0), section="游戏", mod_registry=registry, now=in_season
    )
    assert "圣诞特别篇" in help_in
    assert "测试指令-always_on" in help_in

    # 圣诞窗口外（7/1）：圣诞特别篇自动隐藏，常驻 Mod 保留
    off_season = datetime(2026, 7, 1, 12, 0, tzinfo=LOCAL_TIMEZONE)
    help_off = format_help_message(
        time(21, 0), section="游戏", mod_registry=registry, now=off_season
    )
    assert "圣诞特别篇" not in help_off
    assert "测试指令-always_on" in help_off

    # 不传 mod_registry 时也不再硬编码圣诞特别篇
    help_plain = format_help_message(time(21, 0), section="游戏")
    assert "圣诞特别篇" not in help_plain


def test_card_action_registry_dispatch_and_duplicates(tmp_path: Path) -> None:
    runtime, _ = _make_runtime(tmp_path)
    card_registry = CardActionRegistry()
    mod = _SampleMod("card_mod")
    mod_registry = ModRegistry((mod,))
    mod_registry.register_card_actions(card_registry, runtime)

    assert card_registry.has("action_card_mod")
    assert "action_card_mod" in card_registry.registered_actions()

    with pytest.raises(ValueError, match="Duplicate card action"):
        card_registry.register("action_card_mod", mod._on_card)

    evt = SimpleNamespace(value={"action": "action_card_mod", "k": 1})
    handled = asyncio.run(card_registry.dispatch(evt, runtime))
    assert handled is True
    assert mod.card_calls == [evt]

    unknown_evt = SimpleNamespace(value={"action": "not_registered"})
    assert asyncio.run(card_registry.dispatch(unknown_evt, runtime)) is False

    non_dict_evt = SimpleNamespace(value="raw_string")
    assert asyncio.run(card_registry.dispatch(non_dict_evt, runtime)) is False


def test_mention_utils_strip_and_extract() -> None:
    bot_m = MentionRef(user_id="u_bot", name="我是奶龙", is_bot=True)
    bob_m = MentionRef(user_id="u_bob", name="Bob", is_bot=False)

    # 1. 飞书群昵称带 naiva + 不可见字符 + <at> + @_user_N
    raw = "\u200b@我是奶龙 naiva  送平安果 <at user_id='u_bob'>Bob</at> @_user_2 平安夜快乐\ufeff"
    cleaned = strip_all_mentions(raw, (bot_m, bob_m), mentioned_bot=True)
    assert cleaned == "送平安果 平安夜快乐"

    # 2. 独立残留 naiva 前缀
    cleaned2 = strip_all_mentions("naiva：挂圣诞袜 暴富", (bot_m,), mentioned_bot=True)
    assert cleaned2 == "挂圣诞袜 暴富"

    # 3. 飞书未标 is_bot=True 时，仍排除机器人
    bot_unmarked = MentionRef(user_id="u_bot", name="我是奶龙 naiva", is_bot=False)
    ctx1 = _ctx(
        "@我是奶龙 naiva 送平安果 @Bob 快乐",
        mentioned_bot=True,
        mentions=(bot_unmarked, bob_m),
    )
    assert extract_target_mentions(ctx1) == (bob_m,)

    # 4. 机器人改了自定义群昵称且 is_bot=False，正文已剥离机器人 @，靠数量差兜底
    custom_bot = MentionRef(user_id="u_bot", name="群吉祥物", is_bot=False)
    ctx2 = _ctx(
        "送平安果 @Bob 快乐",
        mentioned_bot=True,
        mentions=(custom_bot, bob_m),
    )
    assert extract_target_mentions(ctx2) == (bob_m,)


def test_christmas_mod_end_to_end_and_card_callbacks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(CHRISTMAS_EVENT_FORCE_ENV, raising=False)
    now = datetime(2026, 12, 24, 21, 0, tzinfo=LOCAL_TIMEZONE)
    runtime, delivery = _make_runtime(tmp_path, now=now)
    mod = ChristmasMod()
    registry = ModRegistry((mod,))
    card_registry = CardActionRegistry()
    registry.register_card_actions(card_registry, runtime)

    router = FeatureRouter(FeatureRegistry(registry.to_feature_handlers(runtime)))

    # 1. 活动总览
    hub_plan = asyncio.run(router.route(_ctx("圣诞活动")))
    assert hub_plan.handled is True
    assert "card" in hub_plan.messages[0].content
    assert "奶家圣诞特别篇" in hub_plan.messages[0].content["fallback_text"]

    # 2. 送平安果给 Bob
    bob = MentionRef(user_id="u_bob", name="Bob", is_bot=False)
    send_plan = asyncio.run(
        router.route(_ctx("送平安果 @Bob 平安夜快乐", mentions=(bob,)))
    )
    assert send_plan.handled is True
    assert "赛博平安果" in send_plan.messages[0].content["fallback_text"]

    # 查出刚发的 apple_id，通过卡片回调咬开
    bob_summary = runtime.store.my_christmas_apples(
        chat_id="chat_mod", user_id="u_bob", season_year=2026, now=now
    )
    assert len(bob_summary.unopened) == 1
    apple_id = bob_summary.unopened[0].apple_id

    bite_event = SimpleNamespace(
        chat_id="chat_mod",
        message_id="card_msg_apple",
        operator_id="u_bob",
        value={"action": CHRISTMAS_APPLE_BITE_ACTION, "apple_id": apple_id},
    )
    assert asyncio.run(card_registry.dispatch(bite_event, runtime)) is True
    assert len(delivery.updated) == 1
    assert delivery.updated[0][0] == "card_msg_apple"

    # 3. 挂圣诞袜 -> 卡片回调拆圣诞袜
    hang_plan = asyncio.run(router.route(_ctx("挂圣诞袜 明年不加班")))
    assert hang_plan.handled is True
    assert "明年不加班" in hang_plan.messages[0].content["fallback_text"]

    open_event = SimpleNamespace(
        chat_id="chat_mod",
        message_id="card_msg_stocking",
        operator_id="u_alice",
        value={"action": CHRISTMAS_STOCKING_OPEN_ACTION, "season_year": 2026},
    )
    assert asyncio.run(card_registry.dispatch(open_event, runtime)) is True
    assert len(delivery.updated) == 2
    assert delivery.updated[1][0] == "card_msg_stocking"

    # 4. 非活动窗口时，送平安果返回收官提示，但总览仍可查看
    off_runtime, _ = _make_runtime(
        tmp_path / "off",
        now=datetime(2026, 7, 1, 12, 0, tzinfo=LOCAL_TIMEZONE),
    )
    off_router = FeatureRouter(FeatureRegistry(registry.to_feature_handlers(off_runtime)))
    closed_plan = asyncio.run(
        off_router.route(_ctx("送平安果 @Bob 祝福", mentions=(bob,)))
    )
    assert closed_plan.handled is True
    assert "12/24" in closed_plan.messages[0].content["text"]
