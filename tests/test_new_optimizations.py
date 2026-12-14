from __future__ import annotations

import asyncio
import io
from datetime import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from test_qq_adapter import event, image_bytes, mock_adapter

from nailong_classifier.application import bot
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.imaging.milk_text import (
    parse_milk_meme_command,
    parse_milk_text_command,
    pick_random_meme_caption,
    render_milk_meme,
)
from nailong_classifier.imaging.qq_card import _extract_progress_ratio, _pick_theme, render_qq_card
from nailong_classifier.integrations.mention_chat import select_mention_reply
from nailong_classifier.integrations.sticker_descriptions import (
    StickerDescriptionClient,
    _clean_short_line,
)
from nailong_classifier.persistence.storage import BotStore


def test_qq_naiwa_persona_and_poster_card():
    # QQ 帮助默认是奶蛙人设，飞书是奶龙人设。
    assert bot.format_help_message(time(23, 55), platform="qq").startswith("奶蛙玩法")
    assert bot.format_help_message(time(23, 55), platform="feishu").startswith("奶龙玩法")

    # 卡片默认走奶蛙绿色主题，且识别进度条分值。
    theme, pill = _pick_theme("奶名证书", "原昵称：张三\n新奶名：荷叶奶崽")
    assert theme.tag == "奶蛙卡片"
    assert pill == "奶名证书"
    assert _extract_progress_ratio("88 分") == pytest.approx(0.88)
    assert _extract_progress_ratio("95%") == pytest.approx(0.95)
    assert _extract_progress_ratio("普通文本") is None

    # 带进度条和双头像的海报卡片可正常渲染为 PNG。
    av = image_bytes()
    png = render_qq_card(
        "今日奶家人配对\n奶崽A × 奶崽B\n今日默契度：96%\n提示：发 /配对换一个 每天可换一次。",
        avatars=(av, av),
    )
    with Image.open(io.BytesIO(png)) as img:
        assert img.format == "PNG"
        assert img.width == 760
        assert img.height > 400


def test_qq_avatar_and_member_nickname_extracted_from_event():
    async def exercise():
        adapter, _ = await mock_adapter()
        try:
            payload = event("你好")
            payload["author"]["member_nickname"] = "群内昵称"
            payload["author"]["avatar"] = "https://q.qlogo.cn/qqapp/102498836/abc/100"
            received = []

            async def on_msg(msg):
                received.append(msg)

            adapter.on("message", on_msg)
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", payload)
            assert len(received) == 1
            msg = received[0]
            assert msg.sender_name == "群内昵称"
            assert await adapter.resolve(msg.sender_id) == "群内昵称"
            assert await adapter.resolve_avatar(msg.sender_id) == (
                "https://q.qlogo.cn/qqapp/102498836/abc/100"
            )
        finally:
            await adapter.close()

    asyncio.run(exercise())


def test_mention_chat_dual_persona():
    async def exercise():
        qq_reply = await select_mention_reply("你到底是奶龙还是奶蛙", "", persona="naiwa")
        feishu_reply = await select_mention_reply("你到底是奶龙还是奶蛙", "", persona="nailong")
        assert "我是奶蛙" in qq_reply.text
        assert "我是奶龙" in feishu_reply.text

    asyncio.run(exercise())


def test_qq_group_guess_game_enabled(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)
    store.record_observation(
        image_bytes=image_bytes(),
        source_message_id="bot:v1:qq:qq-main:message:seed-1",
        chat_id="bot:v1:qq:qq-main:chat:group:group-a",
        chat_type="group",
        sender_id="bot:v1:qq:qq-main:user:u1",
        predicted_label="nailong",
        confidence=0.95,
        accepted=True,
    )

    async def exercise():
        adapter, calls = await mock_adapter(visual_cards=False)

        async def connect_events():
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("猜图", id="g1"))
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("奶龙", id="g2"))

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
            messages = [payload for path, payload in calls if path.endswith("/messages")]
            assert len(messages) == 2
            assert messages[0]["msg_type"] == 7
            assert "盲盒猜图开始" in messages[0]["content"]
            assert "抢答正确" in messages[1]["content"]
        finally:
            await adapter.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("style", ["banner", "impact", "polaroid"])
def test_milk_meme_renderer_and_commands(style: str):
    assert parse_milk_meme_command("随机梗图") == (None, "")
    assert parse_milk_meme_command("奶蛙梗图 荷叶躺平") == ("naiwa", "荷叶躺平")
    assert parse_milk_meme_command("奶龙梗图") == ("nailong", "")
    assert parse_milk_meme_command("配字 已老实") == (None, "已老实")
    assert parse_milk_text_command("奶峰生成器 已老实 --底图 奶蛙").photo == "naiwa"
    assert pick_random_meme_caption("naiwa")

    raw = image_bytes()
    out = render_milk_meme(raw, "已老实", style=style, role="naiwa")
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "PNG"
        assert img.width >= 540
        assert img.height >= 280


def test_aily_vision_dub_and_meme_caption_helpers(monkeypatch):
    assert _clean_short_line("奶龙：「鸡腿拿来吧你！」\n解释说明", max_chars=24) == "鸡腿拿来吧你！"
    assert _clean_short_line("  「已老实」 ", max_chars=14) == "已老实"

    client = StickerDescriptionClient(
        base_url="http://127.0.0.1:19883",
        api_key="aily",
    )

    async def fake_analyze(self, image_bytes, *, prompt, image_url=None, **_kwargs):
        if "配音台词" in prompt:
            return SimpleNamespace(text="奶蛙：哦齁齁，荷叶归我了！", total_tokens=10)
        return SimpleNamespace(text="「班味太重」", total_tokens=8)

    monkeypatch.setattr(StickerDescriptionClient, "analyze_image", fake_analyze)

    async def exercise():
        dub = await client.generate_dub_line(
            image_bytes(), voice="naiwa", image_url="https://s3-imfile.feishucdn.com/static-resource/v1/x~"
        )
        cap = await client.generate_meme_caption(
            image_bytes(), role="naiwa", image_url="https://s3-imfile.feishucdn.com/static-resource/v1/x~"
        )
        assert dub == "哦齁齁，荷叶归我了！"
        assert cap == "班味太重"

    asyncio.run(exercise())


def test_catalog_sync_pause_after_max_attempts(tmp_path: Path):
    store = BotStore(tmp_path)
    asset = store.record_observation(
        image_bytes=image_bytes(),
        source_message_id="msg-1",
        chat_id="chat-1",
        chat_type="group",
        sender_id="user-1",
        discoverer_name="张三",
        predicted_label="nailong",
        confidence=0.95,
        accepted=True,
    ).asset
    store.mark_catalog_document_sync_failed(
        document_id="doc-1",
        asset_id=asset.id,
        error="boom",
        retry_delay_seconds=60,
        pause=True,
    )
    assert store.pending_catalog_document_sync(document_id="doc-1") == []
    assert store.catalog_document_sync_counts(document_id="doc-1") == {"paused": 1}
