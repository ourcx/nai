"""Wave 3 经典 18 个 Mod 单元测试：覆盖 Spec、匹配规则、行为逻辑与平台分支。"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from nailong_classifier.application.context import MentionRef, MessageContext, ResourceRef
from nailong_classifier.application.mods.base import BotMod
from nailong_classifier.application.mods.classic_family_mod import (
    MilkFamilyLookupMod,
    MilkFortuneMod,
    MilkNameForOtherMod,
    MilkNameMod,
    MilkPairMod,
    QQMilkFamilyMod,
)
from nailong_classifier.application.mods.guess_catalog_mod import (
    CatalogMod,
    DailyStatsMod,
    GuessGameMod,
    HunterRankingMod,
)
from nailong_classifier.application.mods.image_tools_mod import (
    DouyinTopicMod,
    EnterpriseEmojiMod,
    HdrMilkImageMod,
    ImageCorrectionMod,
    MilkAvatarMod,
    MilkTextMod,
    RandomMilkImageMod,
    WeirdImageMod,
)
from nailong_classifier.application.mods.registry import ModRegistry
from nailong_classifier.application.runtime import BotRuntime

ALL_18_MODS = (
    MilkPairMod,
    EnterpriseEmojiMod,
    RandomMilkImageMod,
    MilkAvatarMod,
    MilkTextMod,
    MilkNameForOtherMod,
    MilkNameMod,
    MilkFortuneMod,
    QQMilkFamilyMod,
    MilkFamilyLookupMod,
    DouyinTopicMod,
    HdrMilkImageMod,
    WeirdImageMod,
    ImageCorrectionMod,
    DailyStatsMod,
    CatalogMod,
    GuessGameMod,
    HunterRankingMod,
)


def _sample_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (255, 220, 120)).save(buf, format="PNG")
    return buf.getvalue()


@dataclass
class _FakeSendResult:
    success: bool = True
    error: Any = None


@dataclass
class _FakeScope:
    platform: str = "feishu"
    instance_id: str = "test-inst"

    def raw(self, kind: str, uid: str) -> str:
        _ = kind
        return uid.removeprefix("feishu:")


@dataclass
class _FakeChannel:
    scope: _FakeScope = field(default_factory=_FakeScope)
    guess_answers_with_mention: bool = False
    members: list[Any] = field(default_factory=list)
    resolved_names: dict[str, str] = field(default_factory=dict)
    avatar_urls: dict[str, str] = field(default_factory=dict)
    image_target: Any = None
    downloaded_bytes: bytes | None = None

    async def get_chat_members(self, chat_id: str) -> list[Any]:
        _ = chat_id
        return list(self.members)

    async def resolve(self, user_id: str, fallback: str = "神秘奶友") -> str:
        return self.resolved_names.get(user_id, fallback)

    async def resolve_avatar(self, user_id: str) -> str | None:
        return self.avatar_urls.get(user_id)

    async def resolve_image_target(self, message: Any) -> Any:
        _ = message
        return self.image_target or SimpleNamespace(file_key=None, analysis_url=None)

    async def download_target(self, target: Any) -> bytes | None:
        _ = target
        return self.downloaded_bytes


class _FakeDelivery:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []

    async def send(
        self,
        chat_id: str,
        content: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> _FakeSendResult:
        self.sent.append((chat_id, dict(content), dict(options) if options else None))
        return _FakeSendResult(success=True)

    async def update_card(self, message_id: str, payload: dict[str, Any]) -> _FakeSendResult:
        _ = (message_id, payload)
        return _FakeSendResult(success=True)


def _make_runtime(
    *,
    platform: str = "feishu",
    store: Any = None,
    channel: _FakeChannel | None = None,
    services: Any = None,
    extra_helpers: dict[str, Any] | None = None,
) -> tuple[BotRuntime, dict[str, list[Any]]]:
    recorded: dict[str, list[Any]] = {
        "replies": [],
        "cards": [],
        "images": [],
        "milk_images": [],
    }
    delivery = _FakeDelivery()
    chan = channel or _FakeChannel(scope=_FakeScope(platform=platform))

    async def reply(msg: Any, text: str) -> _FakeSendResult:
        recorded["replies"].append((msg, text))
        return _FakeSendResult(success=True)

    async def reply_card(msg: Any, card: dict[str, Any], text: str) -> _FakeSendResult:
        recorded["cards"].append((msg, card, text))
        return _FakeSendResult(success=True)

    async def reply_image(msg: Any, source: Any, caption: str) -> _FakeSendResult:
        recorded["images"].append((msg, source, caption))
        return _FakeSendResult(success=True)

    async def send_milk_image(msg: Any, asset: Any, **kwargs: Any) -> _FakeSendResult:
        recorded["milk_images"].append((msg, asset, kwargs))
        return _FakeSendResult(success=True)

    runtime = BotRuntime(
        store=store or SimpleNamespace(
            proactive_enabled=lambda _cid: False,
            meme_name_materials=lambda limit=60: (),
        ),
        delivery=delivery,
        channel=chan,
        platform=platform,
        chat_message_locks={},
        banners={},
        resolve_user_label=AsyncMock(return_value=("奶友", "u1")),
        resolve_milk_plan_label=AsyncMock(return_value="奶友"),
        upload_feishu_card_image=AsyncMock(return_value=None),
        services=services,
        reply=reply,
        reply_card=reply_card,
        reply_image=reply_image,
        send_milk_image=send_milk_image,
        extra_helpers=dict(extra_helpers or {}),
    )
    recorded["delivery"] = delivery.sent
    return runtime, recorded


def _ctx(
    text: str,
    *,
    platform: str = "feishu",
    chat_type: str = "group",
    mentioned_bot: bool = True,
    content_type: str = "text",
    sender_id: str = "u_self",
    sender_name: str | None = "小七",
    reply_to_message_id: str | None = None,
    resources: tuple[ResourceRef, ...] = (),
    mentions: tuple[MentionRef, ...] = (),
    metadata: dict[str, Any] | None = None,
) -> MessageContext:
    return MessageContext(
        platform=platform,
        message_id="m_1",
        chat_id="c_1",
        sender_id=sender_id,
        sender_name=sender_name,
        text=text,
        chat_type=chat_type,
        content_type=content_type,
        mentioned_bot=mentioned_bot,
        reply_to_message_id=reply_to_message_id,
        resources=resources,
        mentions=mentions,
        metadata=metadata or {},
    )


# ---- Spec & Registry tests ----


def test_all_18_mods_spec_priorities_and_metadata() -> None:
    expected = [
        ("milk_pair", 9_960, "奶名"),
        ("enterprise_emoji", 9_900, "表情"),
        ("random_milk_image", 9_800, "识图"),
        ("milk_avatar", 9_750, "创作"),
        ("milk_text", 9_700, "创作"),
        ("milk_name_for_other", 9_600, "奶名"),
        ("milk_name", 9_500, "奶名"),
        ("milk_fortune", 9_400, "奶签"),
        ("qq_milk_family", 9_300, "奶名"),
        ("milk_family_lookup", 9_200, "奶名"),
        ("douyin_topic", 9_100, "识图"),
        ("hdr_milk_image", 9_000, "识图"),
        ("weird_image", 8_900, "识图"),
        ("image_correction", 8_800, "识图"),
        ("daily_stats", 8_700, "设置"),
        ("catalog", 8_600, "识图"),
        ("guess_game", 8_500, "游戏"),
        ("hunter_ranking", 8_400, "游戏"),
    ]
    registry = ModRegistry()
    for mod_cls in ALL_18_MODS:
        mod = mod_cls()
        assert isinstance(mod, BotMod)
        assert mod.help_entries, f"{mod.mod_id} missing help_entries"
        assert mod.ai_cues is not None and mod.ai_cues.cues, f"{mod.mod_id} missing ai_cues"
        registry.register(mod)

    actual = [(m.mod_id, m.priority, m.category) for m in registry.mods()]
    assert actual == expected
    assert len(registry.export_ai_catalog()) == 18


# ---- classic_family_mod tests ----


def test_milk_pair_mod_group_feishu_and_p2p() -> None:
    mod = MilkPairMod()
    assert mod.matches(_ctx("奶家人配对"))
    assert mod.matches(_ctx("配对换一个"))
    assert mod.matches(_ctx("换一个"))
    assert not mod.matches(_ctx("今天天气不错"))
    assert not mod.matches(_ctx("奶家人配对", content_type="image"))

    # p2p rejected
    rt, rec = _make_runtime()
    plan = asyncio.run(mod.handle(_ctx("奶家人配对", chat_type="p2p"), rt))
    assert plan.handled
    assert "群里玩" in rec["replies"][0][1]

    # feishu group card
    store = SimpleNamespace(
        record_milk_family_members=lambda members, chat_id: None,
        identity_hash=lambda uid: f"h_{uid}",
        milk_name_for_user=lambda uid: SimpleNamespace(milk_name="奶七"),
        daily_milk_pair=lambda cid, uid, name_options, reroll: {
            "partner_name": "奶蛙王",
            "partner_hash": "h_u2",
            "compatibility": 96,
            "notice": "",
            "avatar": None,
        },
        meme_name_materials=lambda limit=60: (),
    )
    chan = _FakeChannel(members=[SimpleNamespace(id="u2", name="小明")])
    rt, rec = _make_runtime(store=store, channel=chan, extra_helpers={"family_member_ids": {}})
    plan = asyncio.run(mod.handle(_ctx("奶家人配对"), rt))
    assert plan.handled
    assert len(rec["cards"]) == 1
    assert "奶七 × 奶蛙王" in rec["cards"][0][2]
    assert "96%" in rec["cards"][0][2]


def test_milk_name_for_other_and_milk_name_and_lookup() -> None:
    other_mod = MilkNameForOtherMod()
    self_mod = MilkNameMod()
    lookup_mod = MilkFamilyLookupMod()

    mentions = (
        MentionRef(user_id="bot", name="我是奶龙", is_bot=True),
        MentionRef(user_id="u2", name="小明", is_bot=False),
    )
    assert other_mod.matches(_ctx("给 @小明 求赐名", mentions=mentions))
    assert not other_mod.matches(_ctx("求赐名", mentions=mentions))
    assert self_mod.matches(_ctx("求赐名"))
    assert self_mod.matches(_ctx("取奶名 奶狗"))
    assert not self_mod.matches(_ctx("求赐名", mentioned_bot=False, chat_type="group"))
    assert self_mod.matches(_ctx("求赐名", mentioned_bot=False, chat_type="p2p"))

    assert lookup_mod.matches(_ctx("@小明", mentions=mentions))
    assert not lookup_mod.matches(_ctx("@小明", mentions=mentions, reply_to_message_id="m0"))
    assert not lookup_mod.matches(
        _ctx("@小明", mentions=mentions, resources=(ResourceRef("image", "k1"),))
    )

    # Test MilkNameMod custom empty prompt
    rt, rec = _make_runtime()
    plan = asyncio.run(self_mod.handle(_ctx("取奶名"), rt))
    assert plan.handled
    assert "取奶名 奶狗" in rec["replies"][0][1]

    # Test MilkNameMod custom valid on feishu
    store = SimpleNamespace(
        milk_name_for_user=lambda uid: None,
        milk_family_member=lambda uid: None,
        record_milk_family_member=lambda uid, display_name: None,
        assign_milk_name=lambda uid, **kw: SimpleNamespace(
            milk_name=kw["milk_name"],
            original_name=kw["original_name"],
            original_name_known=kw.get("original_name_known", True),
        ),
        meme_name_materials=lambda limit=60: (),
    )
    rt, rec = _make_runtime(store=store)
    plan = asyncio.run(self_mod.handle(_ctx("取奶名 奶狗"), rt))
    assert plan.handled
    assert "奶狗" in rec["replies"][0][1]

    # Test MilkNameForOtherMod
    speech_calls: list[tuple[str, str]] = []
    image_req_calls: list[str] = []

    async def fake_reply_speech(msg: Any, text: str, speech: str) -> None:
        _ = msg
        speech_calls.append((text, speech))

    async def fake_req_image(msg: Any, milk_name: str) -> None:
        _ = msg
        image_req_calls.append(milk_name)

    rt, _ = _make_runtime(
        store=store,
        extra_helpers={
            "reply_with_speech": fake_reply_speech,
            "request_milk_name_image": fake_req_image,
        },
    )
    plan = asyncio.run(other_mod.handle(_ctx("给 @小明 求赐名", mentions=mentions), rt))
    assert plan.handled
    assert len(speech_calls) == 1
    assert "小明" in speech_calls[0][0]
    assert len(image_req_calls) == 1

    # Test MilkFamilyLookupMod unregistered member
    rt, rec = _make_runtime(store=store)
    plan = asyncio.run(lookup_mod.handle(_ctx("@小明", mentions=mentions), rt))
    assert plan.handled
    assert "还没被我认到是奶家人" in rec["replies"][0][1]


def test_milk_fortune_mod_draw_detail_and_history() -> None:
    mod = MilkFortuneMod()
    assert mod.matches(_ctx("今日奶运"))
    assert mod.matches(_ctx("奶签收藏册"))
    assert mod.matches(_ctx("奶签历史 2"))
    assert mod.matches(_ctx("奶签详情 2026-11-04"))
    assert not mod.matches(_ctx("天气预报"))

    fake_fortune = SimpleNamespace(
        title="大奶吉",
        character="奶龙",
        set_name="日常套",
        face="鸡腿满仓",
        headline="今天适合吃鸡腿",
        score=99,
        banter=88,
        special_luck_label="鸡腿运",
        special_luck=95,
        good="摸鱼",
        avoid="加班",
        lucky_item="大鸡腿",
        keyword="开心",
        mood="满电",
        lucky_companion="奶蛙",
        lucky_color="奶油黄",
        message="诸事顺遂",
        daily_event="捡到一根鸡腿",
    )
    store = SimpleNamespace(
        draw_milk_fortune=lambda **kw: fake_fortune,
        daily_quote=lambda **kw: SimpleNamespace(
            text="我是奶龙", source="naiva-abstract", speaker="奶龙"
        ),
        milk_name_for_user=lambda uid: SimpleNamespace(milk_name="奶七"),
        milk_fortune_on=lambda **kw: fake_fortune if kw["day"] == "2026-11-04" else None,
        milk_fortune_collection=lambda **kw: SimpleNamespace(
            total=1,
            faces={"鸡腿满仓"},
            streak=1,
            longest_streak=1,
            completed_sets=(),
            page=kw["page"],
            pages=1,
            entries=[SimpleNamespace(day="2026-11-04", fortune=fake_fortune)],
        ),
    )
    rt, rec = _make_runtime(store=store)

    # Daily draw
    plan = asyncio.run(mod.handle(_ctx("今日奶运"), rt))
    assert plan.handled
    assert len(rec["cards"]) == 1
    assert "大奶吉" in rec["cards"][0][2]

    # Invalid date detail
    plan = asyncio.run(mod.handle(_ctx("奶签详情 bad-date"), rt))
    assert plan.handled
    assert "年-月-日" in rec["replies"][-1][1]

    # Valid detail
    plan = asyncio.run(mod.handle(_ctx("奶签详情 2026-11-04"), rt))
    assert plan.handled
    assert "奶签回看" in rec["cards"][-1][2]

    # Invalid page
    plan = asyncio.run(mod.handle(_ctx("奶签历史 99999"), rt))
    assert plan.handled
    assert "页码请填 1 到 10000" in rec["replies"][-1][1]

    # Valid history
    plan = asyncio.run(mod.handle(_ctx("奶签历史 1"), rt))
    assert plan.handled
    assert "奶签历史" in rec["cards"][-1][2]


def test_qq_milk_family_mod() -> None:
    mod = QQMilkFamilyMod()
    assert mod.matches(_ctx("接奶", platform="qq", mentioned_bot=True))
    assert mod.matches(_ctx("奶家人", platform="qq", mentioned_bot=True))
    assert not mod.matches(_ctx("接奶", platform="feishu", mentioned_bot=True))
    assert not mod.matches(
        _ctx("接奶", platform="qq", mentioned_bot=True, resources=(ResourceRef("image", "k"),))
    )

    asset = SimpleNamespace(id=7, label="nailong")
    store = SimpleNamespace(
        milk_family_member=lambda uid: SimpleNamespace(display_name="鹅厂奶友"),
        random_milk_asset=lambda external_only=False: asset,
    )
    rt, rec = _make_runtime(platform="qq", store=store)
    plan = asyncio.run(mod.handle(_ctx("接奶", platform="qq", sender_name="小Q"), rt))
    assert plan.handled
    assert len(rec["milk_images"]) == 1
    assert "小Q，奶家人接奶" in rec["milk_images"][0][2]["caption"]


# ---- image_tools_mod tests ----


def test_enterprise_emoji_mod() -> None:
    mod = EnterpriseEmojiMod()
    assert mod.matches(_ctx("奶龙表情 鸡腿", platform="feishu", mentioned_bot=True))
    assert not mod.matches(_ctx("奶龙表情 鸡腿", platform="qq", mentioned_bot=True))
    assert not mod.matches(
        _ctx("奶龙表情 鸡腿", platform="feishu", metadata={"feishu_emoji_enabled": False})
    )

    rt, rec = _make_runtime(
        extra_helpers={"feishu_emoji_ids": {"鸡腿": "99999999999999999"}}
    )
    plan = asyncio.run(mod.handle(_ctx("奶龙表情 鸡腿"), rt))
    assert plan.handled
    emotion = rec["delivery"][0][1]["post"]["zh_cn"]["content"][0][0]
    assert emotion["emoji_type"] == "99999999999999999"

    # Unknown name lists available emojis
    plan = asyncio.run(mod.handle(_ctx("奶龙表情 不存在"), rt))
    assert plan.handled
    assert "可以点播这些小表情：鸡腿" in rec["replies"][-1][1]


def test_random_milk_image_and_hdr_milk_image_mods() -> None:
    rand_mod = RandomMilkImageMod()
    hdr_mod = HdrMilkImageMod()
    assert rand_mod.matches(_ctx("随机奶图"))
    assert hdr_mod.matches(_ctx("HDR奶图"))
    assert hdr_mod.matches(_ctx("hdr奶龙"))

    asset = SimpleNamespace(id=1, label="nailong")
    store = SimpleNamespace(
        proactive_enabled=lambda _cid: False,
        random_milk_asset=lambda external_only=False: asset,
    )
    rt, rec = _make_runtime(store=store)
    assert asyncio.run(rand_mod.handle(_ctx("随机奶图"), rt)).handled
    assert rec["milk_images"][0][2]["hdr_probability"] == 0

    assert asyncio.run(hdr_mod.handle(_ctx("HDR奶图"), rt)).handled
    assert rec["milk_images"][1][2]["hdr_probability"] == 1.0


def test_milk_avatar_mod_qq_no_image_and_feishu_success(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = MilkAvatarMod()
    assert mod.matches(_ctx("奶龙化", mentioned_bot=True))
    assert mod.matches(_ctx("奶蛙化 @小明", mentioned_bot=True))
    assert not mod.matches(_ctx("奶龙化", mentioned_bot=False, chat_type="group"))

    # Feishu missing avatar URL
    rt, rec = _make_runtime(channel=_FakeChannel(avatar_urls={}))
    plan = asyncio.run(mod.handle(_ctx("奶龙化"), rt))
    assert plan.handled
    assert "拿不到这个群友的头像" in rec["replies"][0][1]

    # QQ without image target
    class _QQChannelNoResolve:
        scope = _FakeScope(platform="qq")

        async def resolve_image_target(self, msg: Any) -> Any:
            _ = msg
            return SimpleNamespace(file_key=None)

        async def download_target(self, target: Any) -> bytes | None:
            _ = target
            return None

    rt_qq, rec_qq = _make_runtime(platform="qq", channel=_QQChannelNoResolve())  # type: ignore[arg-type]
    plan = asyncio.run(mod.handle(_ctx("奶蛙化", platform="qq"), rt_qq))
    assert plan.handled
    assert "请附带图片" in rec_qq["replies"][0][1]


def test_milk_text_mod_help_and_meme(tmp_path: Path) -> None:
    mod = MilkTextMod()
    assert mod.matches(_ctx("奶峰生成器 帮助"))
    assert mod.matches(_ctx("随机梗图"))
    assert mod.matches(_ctx("配字 今天摸鱼"))
    assert not mod.matches(_ctx("随机梗图", mentioned_bot=False, chat_type="group"))

    rt, rec = _make_runtime()
    plan = asyncio.run(mod.handle(_ctx("奶峰生成器 帮助"), rt))
    assert plan.handled
    assert "奶峰生成器" in rec["replies"][0][1]

    # Meme with random asset
    img_path = tmp_path / "milk.png"
    img_path.write_bytes(_sample_png_bytes())
    store = SimpleNamespace(
        random_milk_asset=lambda label=None, external_only=False: SimpleNamespace(
            id=10, label="nailong", path=img_path
        )
    )
    rt, rec = _make_runtime(store=store)
    plan = asyncio.run(mod.handle(_ctx("配字 今天摸鱼"), rt))
    assert plan.handled
    assert len(rec["images"]) == 1
    assert isinstance(rec["images"][0][1], bytes)


def test_douyin_topic_weird_and_correction_mods() -> None:
    dy_mod = DouyinTopicMod()
    weird_mod = WeirdImageMod()
    corr_mod = ImageCorrectionMod()

    assert dy_mod.matches(_ctx("#奶龙", mentioned_bot=True))
    assert not dy_mod.matches(_ctx("#奶龙", mentioned_bot=False))
    assert weird_mod.matches(_ctx("标怪图"))
    assert weird_mod.matches(_ctx("取消怪图"))
    assert corr_mod.matches(_ctx("纠正为奶龙"))
    assert corr_mod.matches(_ctx("改成奶蛙"))

    # Douyin hit
    async def fake_cached(keywords: tuple[str, ...]) -> list[Any]:
        return [SimpleNamespace(keyword=keywords[0], url="https://v.douyin.com/abc")]

    rt, rec = _make_runtime(extra_helpers={"cached_douyin_videos": fake_cached})
    assert asyncio.run(dy_mod.handle(_ctx("#奶龙"), rt)).handled
    assert "https://v.douyin.com/abc" in rec["replies"][0][1]

    # WeirdImageMod mark & missing ref
    store = SimpleNamespace(
        mark_weird_reference=lambda ref, weird: SimpleNamespace(id=42),
        correct_label=lambda ref, label: SimpleNamespace(
            asset_id=42, old_label="other", new_label=label
        ),
    )
    notified: list[bool] = []
    services = SimpleNamespace(notify_catalog_changed=lambda: notified.append(True))
    rt, rec = _make_runtime(store=store, services=services)

    assert asyncio.run(weird_mod.handle(_ctx("标怪图"), rt)).handled
    assert "请回复一张奶图" in rec["replies"][-1][1]

    assert asyncio.run(weird_mod.handle(_ctx("标怪图", reply_to_message_id="m_img"), rt)).handled
    assert "#0042 已加入怪图池" in rec["replies"][-1][1]

    # ImageCorrectionMod
    assert asyncio.run(
        corr_mod.handle(_ctx("纠正为奶龙", reply_to_message_id="m_img"), rt)
    ).handled
    assert "#0042 从其他改为奶龙" in rec["replies"][-1][1]
    assert notified == [True]


# ---- guess_catalog_mod tests ----


def test_daily_stats_catalog_and_hunter_ranking_mods(tmp_path: Path) -> None:
    stats_mod = DailyStatsMod()
    cat_mod = CatalogMod()
    hunter_mod = HunterRankingMod()

    assert stats_mod.matches(_ctx("今日含奶量"))
    assert cat_mod.matches(_ctx("奶龙图鉴"))
    assert hunter_mod.matches(_ctx("奶龙猎人榜"))

    img_path = tmp_path / "a.png"
    img_path.write_bytes(_sample_png_bytes())
    store = SimpleNamespace(
        daily_stats=lambda cid: SimpleNamespace(
            milk_percent=75, nailong=3, naiwa=0, other=1, total=4, new_nailong=2, milk=3
        ),
        catalog_assets=lambda external_only=False: [
            SimpleNamespace(
                id=3,
                label="nailong",
                seen_count=5,
                discoverer_name="小七",
                path=img_path,
            )
        ],
        catalog_stats=lambda: SimpleNamespace(total=10, nailong=6, naiwa=4, today_new=2),
        hunter_rankings=lambda: [SimpleNamespace(display_name="小七", discovered=8)],
    )
    rt, rec = _make_runtime(store=store)

    assert asyncio.run(stats_mod.handle(_ctx("今日含奶量"), rt)).handled
    assert "75%" in rec["cards"][0][2]

    assert asyncio.run(cat_mod.handle(_ctx("奶龙图鉴"), rt)).handled
    assert len(rec["delivery"]) == 1
    assert rec["delivery"][0][1]["gallery"][0]["caption"].startswith("#0003")

    assert asyncio.run(hunter_mod.handle(_ctx("奶龙猎人榜"), rt)).handled
    assert "🥇 小七：8 张" in rec["replies"][0][1]


def test_guess_game_mod_matches_and_lifecycle(tmp_path: Path) -> None:
    mod = GuessGameMod()
    assert mod.matches(_ctx("猜图"))
    assert mod.matches(_ctx("公布答案"))
    assert mod.matches(_ctx("猜图榜"))
    # Feishu: unmentioned answer matches, mentioned answer does NOT
    assert mod.matches(_ctx("奶龙", platform="feishu", mentioned_bot=False))
    assert not mod.matches(_ctx("奶龙", platform="feishu", mentioned_bot=True))
    # QQ: mentioned answer DOES match
    assert mod.matches(_ctx("奶龙", platform="qq", mentioned_bot=True))

    img_path = tmp_path / "g.png"
    img_path.write_bytes(_sample_png_bytes())
    fake_round = SimpleNamespace(
        id=9,
        answer="nailong",
        asset=SimpleNamespace(id=12, path=img_path),
    )
    closed: list[int] = []
    store = SimpleNamespace(
        start_guess_round=lambda **kw: fake_round,
        open_guess_round=lambda **kw: fake_round,
        close_guess_round=lambda round_id: closed.append(round_id),
        guess_ranking=lambda **kw: [SimpleNamespace(display_name="小七", score=3)],
        settle_guess_round=lambda **kw: SimpleNamespace(
            first_correct=True, already_settled=False, correct=True, answer="nailong"
        ),
    )
    rt, rec = _make_runtime(store=store)

    # Start
    assert asyncio.run(mod.handle(_ctx("猜图"), rt)).handled
    assert len(rec["images"]) == 1
    assert "盲盒猜图开始" in rec["images"][0][2]

    # Settle correct
    assert asyncio.run(mod.handle(_ctx("奶龙", mentioned_bot=False), rt)).handled
    assert len(rec["images"]) == 2
    assert "抢答正确" in rec["images"][1][2]

    # Reveal
    assert asyncio.run(mod.handle(_ctx("公布答案"), rt)).handled
    assert closed == [9]
    assert "本局答案揭晓" in rec["replies"][-1][1]

    # Ranking
    assert asyncio.run(mod.handle(_ctx("猜图榜"), rt)).handled
    assert "🥇 小七：3 分" in rec["replies"][-1][1]
