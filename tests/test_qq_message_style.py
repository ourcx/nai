from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from test_qq_adapter import event, image_bytes, mock_adapter

from nailong_classifier.adapters.base import ErrorCode
from nailong_classifier.adapters.qq import qq_plain_text


def test_qq_markdown_and_command_buttons_escape_body_and_remove_emoji():
    async def exercise():
        adapter, calls = await mock_adapter(custom_keyboard_enabled=True)
        try:
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event())
            chat = adapter.scope.key("chat", "group:group-a")
            text = "今日奶运：奶友\n幸运物：🥛 牛奶\n[昵称](https://fake.test)\n稀有度：★★★☆☆"
            assert (await adapter.send(chat, {"card": {}, "fallback_text": text})).success
            payload = calls[-1][1]
            assert payload["msg_type"] == 2 and "content" not in payload
            assert payload["markdown"]["content"].startswith("# 今日奶运")
            assert "**幸运物：**" in payload["markdown"]["content"]
            assert r"\[昵称\]\(https://fake.test\)" in payload["markdown"]["content"]
            assert "3 星" in payload["markdown"]["content"]
            assert "🥛" not in str(payload)
            buttons = [
                button for row in payload["keyboard"]["content"]["rows"]
                for button in row["buttons"]
            ]
            assert [button["action"]["data"] for button in buttons] == [
                "今日奶运", "奶签收藏册", "奶签历史", "帮助"
            ]
            assert all(button["action"]["type"] == 2 and button["action"]["enter"]
                       for button in buttons)
            assert (await adapter.send(
                chat, {"image": {"source": image_bytes()}, "caption": "🥛 奶图"}
            )).success
            assert calls[-1][1]["msg_type"] == 7
            assert calls[-1][1]["content"] == "奶图"
            assert "keyboard" not in calls[-1][1]
        finally:
            await adapter.close()
    asyncio.run(exercise())


@pytest.mark.parametrize("options,expected", [
    ({}, None),
    ({"keyboard_template_id": "approved-id"}, {"id": "approved-id"}),
])
def test_qq_default_does_not_assume_custom_button_permission(options, expected):
    async def exercise():
        adapter, calls = await mock_adapter(**options)
        try:
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event())
            assert (await adapter.send(
                adapter.scope.key("chat", "group:group-a"), {"text": "奶签历史\n暂无"}
            )).success
            assert calls[-1][1].get("keyboard") == expected
        finally:
            await adapter.close()
    asyncio.run(exercise())


@pytest.mark.parametrize("failure,expected_types,error_code", [
    ("rejected", [2, 2, 0], None),
    ("timeout", [2], ErrorCode.SEND_TIMEOUT),
    ("server", [2], ErrorCode.UNKNOWN),
])
def test_qq_style_falls_back_only_after_definite_rejection(failure, expected_types, error_code):
    payloads = []

    def api(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        if failure == "timeout":
            raise httpx.ReadTimeout("uncertain result", request=request)
        if failure == "server":
            return httpx.Response(500, json={"code": 123})
        if payload["msg_type"] == 2:
            return httpx.Response(403, json={"code": 123})
        return httpx.Response(200, json={"id": "plain"})

    async def exercise():
        adapter, _ = await mock_adapter(api=api, custom_keyboard_enabled=True)
        try:
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event())
            result = await adapter.send(
                adapter.scope.key("chat", "group:group-a"), {"text": "奶签历史\n暂无"}
            )
            assert [payload["msg_type"] for payload in payloads] == expected_types
            assert all(payload["msg_seq"] == 1 for payload in payloads)
            if error_code:
                assert not result.success and result.error.code == error_code
            else:
                assert result.success
                assert "keyboard" in payloads[0] and "keyboard" not in payloads[1]
        finally:
            await adapter.close()
    asyncio.run(exercise())


def test_qq_plain_mode_strips_emoji_sequences_and_preserves_numbers():
    assert qq_plain_text("👨‍👩‍👧‍👦 🥛 1️⃣ 🇨🇳 123 ★★★☆☆") == "123 3 星"


def test_qq_fortune_collection_buttons_use_business_commands(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from nailong_classifier.application import bot
    from nailong_classifier.application.services import BackendServices, SerializedPredictor
    from nailong_classifier.persistence.storage import BotStore

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.setattr(bot, "COLD_PERCENT", 0)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)

    async def exercise():
        adapter, calls = await mock_adapter(custom_keyboard_enabled=True)

        async def connect_events():
            for index, command in enumerate(("今日奶运", "奶签收藏册", "奶签历史")):
                await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event(command, id=str(index)))

        monkeypatch.setattr(adapter, "connect", connect_events)
        try:
            predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
            await bot.run_adapter(
                args,
                adapter,
                BackendServices(
                    predictor,
                    store,
                    inference_dispatcher=bot.InferenceDispatcher(predictor),
                ),
            )
            payloads = [payload for path, payload in calls if path.endswith("/messages")]
            assert len(payloads) == 3
            assert all(payload["msg_type"] == 2 for payload in payloads)
            assert any(label in payloads[0]["markdown"]["content"]
                       for label in ("鸡腿运", "荷塘运", "深潜运", "嘴甜运"))
            assert "签面 1/128" in payloads[1]["markdown"]["content"]
            assert "第 1/1 页" in payloads[2]["markdown"]["content"]
        finally:
            await adapter.close()
    asyncio.run(exercise())


def test_qq_help_directory_and_section_command_buttons(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from nailong_classifier.application import bot
    from nailong_classifier.application.services import BackendServices, SerializedPredictor
    from nailong_classifier.persistence.storage import BotStore

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.setattr(bot, "COLD_PERCENT", 0)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))

    def button_data(payload: dict) -> list[tuple[str, str, bool]]:
        return [
            (
                btn["render_data"]["label"],
                btn["action"]["data"],
                btn["action"]["enter"],
            )
            for row in payload["keyboard"]["content"]["rows"]
            for btn in row["buttons"]
        ]

    async def exercise():
        adapter, calls = await mock_adapter()

        async def connect_events():
            for index, command in enumerate(("help", "help 奶签", "help 游戏")):
                await adapter.handle_event(
                    "GROUP_AT_MESSAGE_CREATE",
                    event(command, id=f"qq-help-{index}"),
                )

        monkeypatch.setattr(adapter, "connect", connect_events)
        try:
            await bot.run_adapter(
                args,
                adapter,
                BackendServices(
                    predictor,
                    store,
                    inference_dispatcher=bot.InferenceDispatcher(predictor),
                ),
            )
            payloads = [payload for path, payload in calls if path.endswith("/messages")]
            assert len(payloads) == 3
            assert all(payload["msg_type"] == 2 and "keyboard" in payload for payload in payloads)

            # 目录页：8 个分类按钮 + 4 个高频直达，且不含猜图。
            assert "## 选择分类" in payloads[0]["markdown"]["content"]
            dir_buttons = button_data(payloads[0])
            assert ("奶名", "help 奶名", True) in dir_buttons
            assert ("设置", "help 设置", True) in dir_buttons
            assert ("今日奶运", "今日奶运", True) in dir_buttons
            assert all("猜图" not in cmd for _, cmd, _ in dir_buttons)

            # 分类页（奶签）：带直达与填空按钮，并有返回目录。
            assert "## 奶签" in payloads[1]["markdown"]["content"]
            fortune_buttons = button_data(payloads[1])
            assert ("今日奶运", "今日奶运", True) in fortune_buttons
            assert ("搜语录…", "语录 ", False) in fortune_buttons
            assert ("返回目录", "help", True) in fortune_buttons

            # 分类页（游戏）：恢复猜图按钮，包含盲盒、猜图与漂流瓶。
            game_buttons = button_data(payloads[2])
            assert ("猜图", "猜图", True) in game_buttons
            assert ("猜图榜", "猜图榜", True) in game_buttons
            assert ("奶家族盲盒", "奶家族盲盒", True) in game_buttons
            assert ("找漂流瓶", "找漂流瓶", True) in game_buttons
            assert all(len(row["buttons"]) <= 5 for p in payloads
                       for row in p["keyboard"]["content"]["rows"])
            assert all(len(p["keyboard"]["content"]["rows"]) <= 5 for p in payloads)
        finally:
            await adapter.close()

    asyncio.run(exercise())


def test_qq_markdown_compact_card_and_plain_card_fallback():
    from nailong_classifier.adapters.qq import qq_markdown, qq_plain_card

    sample = (
        "今日奶运：奶龙\n"
        "鸡腿运：88 分\n"
        "关键词：干饭第一名\n"
        "宜：抢鸡腿\n"
        "输入 / 可一键体验更多玩法"
    )
    md = qq_markdown(sample)
    # 连续键值行合并成紧凑引用块，不再每行之间都空一行。
    assert "> **鸡腿运：** 88 分\n> **关键词：** 干饭第一名\n> **宜：** 抢鸡腿" in md
    assert "> 输入 / 可一键体验更多玩法" in md

    plain = qq_plain_card(sample)
    assert plain.startswith("【今日奶运：奶龙】\n────────\n· 鸡腿运： 88 分")
    # 短消息不强行加卡片框。
    assert qq_plain_card("单行回复") == "单行回复"


def test_qq_disables_contest_and_daily_report_and_supports_colloquial_commands():
    from datetime import time

    from nailong_classifier.application import bot
    from nailong_classifier.application.context import MessageContext
    from nailong_classifier.application.features.contest import ContestFeature

    # 1. QQ 彻底隐藏奶蛙大赛入口与文案
    feature = ContestFeature(lambda _ctx, _req: None)  # type: ignore[arg-type]
    qq_ctx = MessageContext(
        platform="qq",
        message_id="m1",
        chat_id="c1",
        sender_id="u1",
        sender_name="用户",
        text="奶蛙大赛",
        chat_type="group",
        content_type="text",
        mentioned_bot=True,
    )
    feishu_ctx = MessageContext(
        platform="feishu",
        message_id="m2",
        chat_id="c2",
        sender_id="u2",
        sender_name="用户",
        text="奶蛙大赛",
        chat_type="group",
        content_type="text",
        mentioned_bot=True,
    )
    assert not feature.matches(qq_ctx)
    assert feature.matches(feishu_ctx)

    qq_create_help = bot.format_help_message(time(23, 55), platform="qq", section="创作")
    assert "奶蛙大赛" not in qq_create_help
    qq_settings_help = bot.format_help_message(time(23, 55), platform="qq", section="设置")
    assert "不自动播报" in qq_settings_help
    qq_create_buttons = bot.build_qq_help_buttons("创作")
    assert all("奶蛙大赛" not in label for row in qq_create_buttons for label, _, _ in row)

    # 2. 口语直达
    assert bot.normalize_colloquial_command("帮我抽个签！") == "今日奶运"
    assert bot.normalize_colloquial_command("开盲盒") == "奶家族盲盒"
    assert bot.normalize_colloquial_command("找搭子") == "奶家人配对"
    assert bot.normalize_colloquial_command("捞瓶子") == "找漂流瓶"
    assert bot.normalize_colloquial_command("来张奶龙") == "随机奶图"
    assert bot.normalize_colloquial_command("看年报") == "年度报告"
    assert bot.normalize_colloquial_command("今天中午吃什么好呢") == "今天中午吃什么好呢"


def test_qq_visual_cards_render_png_and_keep_short_chat_plain():
    import base64

    async def exercise():
        adapter, calls = await mock_adapter(visual_cards=True)
        try:
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event())
            chat = adapter.scope.key("chat", "group:group-a")
            card_text = (
                "奶名证书\n"
                "已为你分配专属奶名\n"
                "原昵称：扶风\n"
                "新奶名：没睡醒奶崽\n"
                "提示：想换一个，再发 /求赐名 就行。"
            )
            res = await adapter.send(chat, {"card": {}, "fallback_text": card_text})
            assert res.success
            upload_path, upload_body = calls[-2]
            send_path, send_body = calls[-1]
            assert upload_path.endswith("/files") and upload_body["file_type"] == 1
            raw_png = base64.b64decode(upload_body["file_data"])
            assert raw_png.startswith(b"\x89PNG\r\n\x1a\n")
            assert send_path.endswith("/messages") and send_body["msg_type"] == 7
            assert "content" not in send_body

            # 单行普通闲聊仍然走纯文本，不渲染卡片图。
            plain_res = await adapter.send(chat, {"text": "我是奶龙！"})
            assert plain_res.success
            assert calls[-1][1]["msg_type"] == 0
            assert calls[-1][1]["content"] == "我是奶龙！"
        finally:
            await adapter.close()

    asyncio.run(exercise())
