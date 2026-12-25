"""Creative & Social Mods 单元测试（Contest, AnnualReport, MilkNetwork, Quote, FluxRoast）。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.mods.annual_report_mod import AnnualReportMod
from nailong_classifier.application.mods.contest_mod import ContestMod
from nailong_classifier.application.mods.flux_roast_mod import FluxRoastMod
from nailong_classifier.application.mods.milk_network_mod import MilkNetworkMod
from nailong_classifier.application.mods.quote_mod import QuoteMod
from nailong_classifier.application.mods.registry import ModRegistry
from nailong_classifier.application.runtime import BotRuntime
from nailong_classifier.persistence.storage import LOCAL_TIMEZONE, BotStore


class _DummyDelivery:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any, Any]] = []
        self.updated: list[tuple[str, Any]] = []

    async def send(self, chat_id: str, content: Any, options: Any = None) -> Any:
        self.sent.append((chat_id, content, options))
        return SimpleNamespace(success=True, error=None)

    async def update_card(self, message_id: str, payload: Any) -> Any:
        self.updated.append((message_id, payload))
        return SimpleNamespace(success=True, error=None)


class _DummyScope:
    def __init__(self, platform: str = "feishu") -> None:
        self.platform = platform
        self.instance_id = f"{platform}:test"

    def raw(self, kind: str, scoped_id: str) -> str:
        _ = kind
        return scoped_id.split(":", 1)[-1]


def _make_runtime(
    tmp_path: Path,
    *,
    platform: str = "feishu",
    now: datetime | None = None,
    meme_knowledge: Any = None,
    speech_dispatcher: Any = None,
    extra_helpers: dict[str, Any] | None = None,
    channel: Any = None,
) -> BotRuntime:
    store = BotStore(tmp_path / "creative_mods.sqlite")
    delivery = _DummyDelivery()

    async def _resolve_user(user_id: str, fallback: str | None = None) -> tuple[str, str]:
        label = fallback or user_id
        return label, label

    async def _resolve_milk_plan(
        _chat_id: str, user_id: str, fallback: str | None = None
    ) -> str:
        return fallback or user_id

    async def _upload_img(_data: bytes) -> str | None:
        return "img_mock"

    runtime = BotRuntime(
        store=store,
        delivery=delivery,
        channel=channel or SimpleNamespace(scope=_DummyScope(platform)),
        platform=platform,
        chat_message_locks={},
        banners={},
        resolve_user_label=_resolve_user,
        resolve_milk_plan_label=_resolve_milk_plan,
        upload_feishu_card_image=_upload_img,
        timezone=LOCAL_TIMEZONE,
        meme_knowledge=meme_knowledge,
        speech_dispatcher=speech_dispatcher,
        extra_helpers=dict(extra_helpers or {}),
    )
    if now is not None:
        runtime.now = lambda: now  # type: ignore[method-assign]
    return runtime


def _ctx(
    text: str,
    *,
    platform: str = "feishu",
    chat_id: str = "chat_creative",
    chat_type: str = "group",
    sender_id: str = "feishu:ou_alice",
    sender_name: str = "Alice",
    mentioned_bot: bool = True,
    mentions: tuple[MentionRef, ...] = (),
    reply_to_message_id: str | None = None,
) -> MessageContext:
    return MessageContext(
        platform=platform,
        chat_id=chat_id,
        chat_type=chat_type,
        message_id="msg_1",
        sender_id=sender_id,
        sender_name=sender_name,
        content_type="text",
        text=text,
        mentioned_bot=mentioned_bot,
        mentions=mentions,
        reply_to_message_id=reply_to_message_id,
    )


def test_mod_specs_and_registry_integration() -> None:
    mods = [
        ContestMod(),
        AnnualReportMod(),
        MilkNetworkMod(),
        QuoteMod(),
        FluxRoastMod(),
    ]
    registry = ModRegistry(mods)

    assert [m.mod_id for m in registry.mods()] == [
        "contest",
        "milk_network",
        "quotes",
        "flux_roast",
        "annual_report",
    ]
    assert registry.get("contest").category == "创作"  # type: ignore[union-attr]
    assert registry.get("contest").priority == 9_938  # type: ignore[union-attr]
    assert registry.get("annual_report").category == "设置"  # type: ignore[union-attr]
    assert registry.get("annual_report").priority == 8_950  # type: ignore[union-attr]
    assert registry.get("milk_network").category == "奶名"  # type: ignore[union-attr]
    assert registry.get("milk_network").priority == 9_930  # type: ignore[union-attr]
    assert registry.get("quotes").category == "奶签"  # type: ignore[union-attr]
    assert registry.get("quotes").priority == 9_840  # type: ignore[union-attr]
    assert registry.get("flux_roast").category == "创作"  # type: ignore[union-attr]
    assert registry.get("flux_roast").priority == 9_835  # type: ignore[union-attr]

    catalog = registry.export_ai_catalog()
    assert len(catalog) == 5
    for item in catalog:
        assert item["cues"]
        assert item["description"]
        assert item["example"]

    assert "奶蛙大赛" in registry.help_text_for_section("创作")
    assert "黑flux" in registry.help_text_for_section("创作")
    assert "年度报告" in registry.help_text_for_section("设置")
    assert "奶CP榜" in registry.help_text_for_section("奶名")
    assert "语录" in registry.help_text_for_section("奶签")


def test_contest_mod_full_lifecycle(tmp_path: Path) -> None:
    async def _run() -> None:
        showcase_calls: list[dict[str, Any]] = []
        wiki_appends: list[dict[str, Any]] = []

        async def _send_showcase(chat_id: str, **kwargs: Any) -> bool:
            showcase_calls.append({"chat_id": chat_id, **kwargs})
            return True

        def _build_card(
            card: dict[str, Any],
            plain: str,
            *,
            mention_open_id: str | None = None,
        ) -> dict[str, Any]:
            return {"card": card, "fallback_text": plain, "mention_open_id": mention_open_id}

        async def _append_entry(**kwargs: Any) -> dict[str, Any]:
            wiki_appends.append(kwargs)
            return {"row_index": 3, "image_uploaded": False}

        channel = SimpleNamespace(
            scope=_DummyScope("feishu"),
            append_contest_entry=_append_entry,
        )
        runtime = _make_runtime(
            tmp_path,
            now=datetime(2026, 4, 10, 12, 0, tzinfo=LOCAL_TIMEZONE),
            channel=channel,
            extra_helpers={
                "build_contest_card_payload": _build_card,
                "send_contest_showcase_to_chat": _send_showcase,
            },
        )
        mod = ContestMod()

        # QQ 平台不开放
        assert not mod.matches(_ctx("奶蛙大赛", platform="qq"))
        assert not mod.matches(_ctx("奶蛙大赛", platform="feishu", mentioned_bot=False))
        assert mod.matches(_ctx("奶蛙大赛", platform="feishu", mentioned_bot=True))

        # 1. overview
        plan = await mod.handle(_ctx("奶蛙大赛"), runtime)
        assert plan.handled and len(plan.tasks) == 1
        result = await plan.tasks[0].run()
        assert result is not None
        assert result.messages[0].content["mention_open_id"] == "ou_alice"
        assert "奶蛙创作大赛" in result.messages[0].content["fallback_text"]

        # 2. inspire
        plan = await mod.handle(_ctx("创作灵感 小游戏"), runtime)
        result = await plan.tasks[0].run()
        assert result is not None
        assert "奶蛙大赛灵感盲盒" in result.messages[0].content["text"]

        # 3. register (valid + wiki sync)
        plan = await mod.handle(
            _ctx("登记作品 美术馆 赛博荷塘夜游 霓虹雨夜里的抽象奶蛙"),
            runtime,
        )
        result = await plan.tasks[0].run()
        assert result is not None
        reply_text = result.messages[0].content["text"]
        assert "作品已登记入驻大赛展播墙" in reply_text
        assert "赛博荷塘夜游" in reply_text
        assert "第 3 行" in reply_text
        assert len(wiki_appends) == 1

        # 4. list
        plan = await mod.handle(_ctx("作品列表"), runtime)
        result = await plan.tasks[0].run()
        assert result is not None
        assert "赛博荷塘夜游" in result.messages[0].content["text"]

        # 5. feature
        plan = await mod.handle(_ctx("标优质 1"), runtime)
        result = await plan.tasks[0].run()
        assert result is not None
        assert "标记为【优质作品】" in result.messages[0].content["text"]

        # 6. cheer (first & duplicate)
        plan = await mod.handle(_ctx("打call 1"), runtime)
        result = await plan.tasks[0].run()
        assert result is not None
        assert "打 call 成功" in result.messages[0].content["text"]

        plan = await mod.handle(_ctx("打call 1"), runtime)
        result = await plan.tasks[0].run()
        assert result is not None
        assert "已经给 #1" in result.messages[0].content["text"]

        # 7. pitch
        plan = await mod.handle(_ctx("帮我拉票 1"), runtime)
        result = await plan.tasks[0].run()
        assert result is not None
        assert "赛博荷塘夜游" in result.messages[0].content["text"]

        # 8. spotlight
        plan = await mod.handle(_ctx("冠名播放 1"), runtime)
        result = await plan.tasks[0].run()
        assert result is None
        assert len(showcase_calls) == 1
        assert showcase_calls[0]["force_featured_style"] is True
        assert showcase_calls[0]["entry"].id == 1

    asyncio.run(_run())


def test_annual_report_mod_personal_and_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        speech_calls: list[tuple[str, str, str]] = []

        async def _send_speech(
            chat_id: str,
            voice: str,
            spoken_text: str,
            *,
            reply_to: str | None = None,
            user_id: str = "",
        ) -> None:
            _ = (reply_to, user_id)
            speech_calls.append((chat_id, voice, spoken_text))

        # 避免测试中耗时渲染真实大海报
        monkeypatch.setattr(
            "nailong_classifier.application.mods.annual_report_mod.render_personal_annual_poster",
            lambda report, assets_dir=None: b"PNG_PERSONAL",
        )
        monkeypatch.setattr(
            "nailong_classifier.application.mods.annual_report_mod.render_group_annual_poster",
            lambda report, assets_dir=None: b"PNG_GROUP",
        )

        runtime = _make_runtime(
            tmp_path,
            platform="feishu",
            now=datetime(2026, 12, 30, 11, 0, tzinfo=LOCAL_TIMEZONE),
            speech_dispatcher=SimpleNamespace(busy=False),
            extra_helpers={"send_annual_report_speech": _send_speech},
        )
        mod = AnnualReportMod()

        assert mod.matches(_ctx("年度报告"))
        assert mod.matches(_ctx("2026 群年度报告"))
        assert not mod.matches(_ctx("今天吃什么"))

        # 私聊发「群年度报告」应提示在群里查看
        p2p_ctx = _ctx("群年度报告", chat_type="p2p", mentioned_bot=False)
        p2p_group_plan = await mod.handle(p2p_ctx, runtime)
        assert p2p_group_plan.handled
        assert not p2p_group_plan.tasks
        assert "要在群里发送" in p2p_group_plan.messages[0].content["text"]

        # 飞书个人年度报告
        plan = await mod.handle(_ctx("年度报告"), runtime)
        assert plan.handled and len(plan.tasks) == 1
        assert plan.tasks[0].lane == "annual_report"
        res = await plan.tasks[0].run()
        assert res is not None
        assert "card" in res.messages[0].content
        assert res.messages[0].content["card_banner"]["source"] == b"PNG_PERSONAL"
        assert len(res.tasks) == 1
        await res.tasks[0].run()
        assert len(speech_calls) == 1

        # QQ 群年度报告返回图片 + 文本
        qq_runtime = _make_runtime(
            tmp_path,
            platform="qq",
            now=datetime(2026, 12, 30, 11, 0, tzinfo=LOCAL_TIMEZONE),
        )
        qq_plan = await mod.handle(_ctx("群年度报告", platform="qq"), qq_runtime)
        qq_res = await qq_plan.tasks[0].run()
        assert qq_res is not None
        assert len(qq_res.messages) == 2
        assert qq_res.messages[0].content["image"]["source"] == b"PNG_GROUP"
        assert "本群奶家年度报告" in qq_res.messages[1].content["text"]

    asyncio.run(_run())


def test_milk_network_mod_actions(tmp_path: Path) -> None:
    async def _run() -> None:
        runtime = _make_runtime(tmp_path, platform="feishu")
        mod = MilkNetworkMod()

        assert mod.matches(_ctx("奶CP榜"))
        assert mod.matches(_ctx("我的奶族谱"))
        bob_mention = MentionRef(user_id="feishu:ou_bob", name="Bob", is_bot=False)
        assert mod.matches(_ctx("我和 @Bob 缘分", mentions=(bob_mention,)))

        # 私聊不可用
        p2p_plan = await mod.handle(_ctx("奶CP榜", chat_type="p2p", mentioned_bot=False), runtime)
        assert "要在群里查看" in p2p_plan.messages[0].content["text"]

        # 空榜单
        empty_plan = await mod.handle(_ctx("奶CP榜"), runtime)
        assert "还没有奶家人配对记录" in empty_plan.messages[0].content["text"]

        # 空族谱
        empty_gen = await mod.handle(_ctx("我的奶族谱"), runtime)
        assert "还没有配对记录" in empty_gen.messages[0].content["text"]

        # 查缘分未 @ 任何人 / @ 自己
        no_target = await mod.handle(_ctx("查缘分"), runtime)
        assert "请 @ 一位群友" in no_target.messages[0].content["text"]

        self_mention = MentionRef(user_id="feishu:ou_alice", name="Alice", is_bot=False)
        self_plan = await mod.handle(_ctx("我和 @Alice 缘分", mentions=(self_mention,)), runtime)
        assert "100% 奶龙自恋狂" in self_plan.messages[0].content["text"]

        # Mock store 返回有数据时的榜单、族谱与缘分
        runtime.store = SimpleNamespace(
            milk_pair_leaderboard=lambda _chat_id: {
                "total_records": 5,
                "top_pairs": [
                    {
                        "left_name": "奶龙",
                        "right_name": "奶蛙",
                        "pair_count": 3,
                        "avg_compatibility": 92,
                        "mutual_days": 2,
                    }
                ],
                "most_loyal": {"name": "奶龙", "ratio_percent": 80, "partner_name": "奶蛙"},
                "most_varied": {"name": "奶蛙", "distinct_partners": 4},
            },
            milk_family_genealogy=lambda _chat_id, _uid: {
                "user_name": "Alice",
                "total_records": 3,
                "distinct_partners": 1,
                "partners": [
                    {
                        "partner_name": "Bob",
                        "pair_count": 3,
                        "max_compatibility": 95,
                        "mutual_days": 1,
                    }
                ],
                "top_admirer": {"name": "Bob", "count": 2},
            },
            milk_pair_affinity=lambda _chat_id, _u1, _u2: {
                "user_name": "Alice",
                "target_name": "Bob",
                "tier": "天生奶搭子",
                "relevance_percent": 88,
                "total_pairs": 3,
                "a_to_b": 2,
                "b_to_a": 1,
                "mutual_days": 1,
                "avg_compatibility": 90,
                "max_compatibility": 96,
                "last_day": "2026-12-20",
            },
        )

        lb_plan = await mod.handle(_ctx("奶CP榜"), runtime)
        assert "card" in lb_plan.messages[0].content
        assert "天选奶CP" in lb_plan.messages[0].content["fallback_text"]

        gen_plan = await mod.handle(_ctx("我的奶族谱"), runtime)
        assert "Alice 的奶族谱" in gen_plan.messages[0].content["text"]
        assert "最常抽到你的人：Bob" in gen_plan.messages[0].content["text"]

        aff_plan = await mod.handle(_ctx("我和 @Bob 缘分", mentions=(bob_mention,)), runtime)
        assert "Alice × Bob 奶缘分档案" in aff_plan.messages[0].content["text"]
        assert "天生奶搭子" in aff_plan.messages[0].content["text"]

    asyncio.run(_run())


def test_quote_mod_quote_meme_trending_and_refresh(tmp_path: Path) -> None:
    async def _run() -> None:
        class MemeKnowledgeError(RuntimeError):
            pass

        class _FakeMemeKnowledge:
            def __init__(self, *, fail: bool = False) -> None:
                self.fail = fail
                self.refreshed = False
                self.looked_up: list[str] = []

            def refresh(self) -> None:
                if self.fail:
                    raise MemeKnowledgeError("network down")
                self.refreshed = True

            def sync(self, _store: Any) -> Any:
                return SimpleNamespace(memes=12, quotes=34)

            def lookup(self, _store: Any, query: str) -> None:
                self.looked_up.append(query)
                if self.fail:
                    raise MemeKnowledgeError("lookup failed")

        fake_mk = _FakeMemeKnowledge()
        runtime = _make_runtime(tmp_path, meme_knowledge=fake_mk)
        mod = QuoteMod()

        assert mod.matches(_ctx("语录"))
        assert mod.matches(_ctx("查梗 奶龙"))
        assert mod.matches(_ctx("热梗"))
        assert mod.matches(_ctx("刷新梗库"))

        # Mock store responses
        runtime.store = SimpleNamespace(
            random_quote=lambda query="": (
                SimpleNamespace(text="今天也要吃鸡腿", speaker="奶龙", source="naiva-abstract")
                if query != "remix"
                else SimpleNamespace(text="二创语录", speaker="虚构人物", source="cnmeme-remix")
            ),
            search_memes=lambda query="", limit=10: [
                SimpleNamespace(
                    title="奶龙梗",
                    summary="我是奶龙，我才是奶龙！",
                    usage_scenario="群里抢身份时使用",
                    source_url="https://example.com/nailong",
                )
            ],
        )

        q_plan = await mod.handle(_ctx("语录"), runtime)
        assert "今天也要吃鸡腿" in q_plan.messages[0].content["text"]
        assert "奶龙 · 语录档案" in q_plan.messages[0].content["text"]

        remix_plan = await mod.handle(_ctx("语录 remix"), runtime)
        assert remix_plan.messages[0].content["text"] == "二创语录"

        meme_plan = await mod.handle(_ctx("查梗 奶龙"), runtime)
        assert fake_mk.looked_up == ["奶龙"]
        assert "我是奶龙，我才是奶龙！" in meme_plan.messages[0].content["text"]

        trend_plan = await mod.handle(_ctx("热梗"), runtime)
        assert "1. 奶龙梗" in trend_plan.messages[0].content["text"]

        # refresh success
        ref_plan = await mod.handle(_ctx("刷新梗库"), runtime)
        assert "正在刷新" in ref_plan.messages[0].content["text"]
        assert len(ref_plan.tasks) == 1
        ref_res = await ref_plan.tasks[0].run()
        assert ref_res is not None
        assert "12 个梗词条，34 句人物语录" in ref_res.messages[0].content["text"]

        # refresh error degrades cleanly
        runtime.meme_knowledge = _FakeMemeKnowledge(fail=True)
        ref_fail_plan = await mod.handle(_ctx("刷新梗库"), runtime)
        ref_fail_res = await ref_fail_plan.tasks[0].run()
        assert ref_fail_res is not None
        assert "梗库刷新失败" in ref_fail_res.messages[0].content["text"]

        # refresh disabled
        runtime.meme_knowledge = None
        ref_off = await mod.handle(_ctx("刷新梗库"), runtime)
        assert "已关闭" in ref_off.messages[0].content["text"]

    asyncio.run(_run())


def test_flux_roast_mod_and_dedup_history(tmp_path: Path) -> None:
    async def _run() -> None:
        runtime = _make_runtime(tmp_path)
        mod = FluxRoastMod(max_history_per_chat=5)

        assert mod.matches(_ctx("黑flux"))
        assert mod.matches(_ctx("吐槽flux 误报"))
        assert mod.matches(_ctx("flux笑话", chat_type="p2p", mentioned_bot=False))
        assert not mod.matches(_ctx("黑flux", mentioned_bot=False))

        plan = await mod.handle(_ctx("黑flux 误报"), runtime)
        assert plan.handled
        assert plan.messages[0].content["text"]

        # 连续触发多次，历史窗口受 max_history_per_chat 限制
        for _ in range(8):
            p = await mod.handle(_ctx("黑flux"), runtime)
            assert p.handled and p.messages[0].content["text"]
        assert len(mod._recent_roasts["chat_creative"]) <= 5

    asyncio.run(_run())
