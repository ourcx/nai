from __future__ import annotations

import asyncio
import io
import json
import random
from pathlib import Path

from PIL import Image

from nailong_classifier.adapters.base import IdentityScope, Message, SendResult
from nailong_classifier.application import bot as bot_module
from nailong_classifier.application.context import MessageContext
from nailong_classifier.application.features.pixel_art import (
    PixelArtFeature,
    parse_pixel_art_request,
)
from nailong_classifier.application.inference_dispatch import InferenceDispatcher
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.application.work_scheduler import LaneConfig, WorkScheduler
from nailong_classifier.classification.model import Prediction
from nailong_classifier.imaging.pixel_card import (
    MAX_CARD_JSON_BYTES,
    build_pixel_art_card,
    image_to_emoji_pixel_art,
)
from nailong_classifier.persistence.storage import BotStore


def _make_striped_png(width: int = 40, height: int = 40) -> bytes:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for y in range(height):
        for x in range(width):
            if y < height // 2:
                img.putpixel((x, y), (255, 220, 40, 255))
            else:
                img.putpixel((x, y), (60, 180, 90, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_noise_png(width: int = 80, height: int = 80) -> bytes:
    rng = random.Random(20261127)
    img = Image.new("RGB", (width, height))
    pixels = [
        (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255))
        for _ in range(width * height)
    ]
    img.putdata(pixels)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_build_pixel_art_card_structure_and_rle() -> None:
    result = build_pixel_art_card(
        _make_striped_png(),
        width=20,
        max_colors=8,
        caption="像素奶蛙",
    )
    assert result.card["schema"] == "2.0"
    colors = result.card["config"]["style"]["color"]
    assert 1 <= len(colors) <= 8
    for token, spec in colors.items():
        assert token.startswith("c")
        assert spec["light_mode"].startswith("rgba(")
        assert spec["dark_mode"] == spec["light_mode"]

    md_content = result.card["body"]["elements"][0]["content"]
    lines = md_content.splitlines()
    assert len(lines) == result.height
    assert "█" * 20 in lines[0]
    assert result.json_bytes <= MAX_CARD_JSON_BYTES
    assert "像素奶蛙" in result.fallback_text


def test_build_pixel_art_card_respects_size_budget_on_noisy_image() -> None:
    result = build_pixel_art_card(
        _make_noise_png(),
        width=36,
        max_colors=32,
        max_json_bytes=12_000,
    )
    encoded = json.dumps(result.card, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(encoded) == result.json_bytes
    assert result.json_bytes <= 12_000


def test_image_to_emoji_pixel_art() -> None:
    art = image_to_emoji_pixel_art(_make_striped_png(), width=8)
    lines = art.splitlines()
    assert len(lines) == 8
    assert "🟨" in lines[0]
    assert "🟩" in lines[-1]


def test_parse_pixel_art_request_variants() -> None:
    req = parse_pixel_art_request("像素化")
    assert req is not None and req.label_override is None and req.width is None

    req_w = parse_pixel_art_request("像素奶蛙 24")
    assert req_w is not None and req_w.label_override == "naiwa" and req_w.width == 24

    req_l = parse_pixel_art_request("把这张图转成字符画")
    assert req_l is not None and req_l.label_override is None

    assert parse_pixel_art_request("今天吃什么") is None
    assert parse_pixel_art_request("像素化一下顺便聊聊天气") is None


def test_pixel_art_feature_matches_group_and_p2p() -> None:
    async def noop(_ctx, _req):
        raise AssertionError("should not run")

    feature = PixelArtFeature(noop)
    ctx_group_no_at = MessageContext(
        platform="feishu",
        message_id="m1",
        chat_id="c1",
        sender_id="u1",
        text="像素化",
        chat_type="group",
        mentioned_bot=False,
    )
    assert not feature.matches(ctx_group_no_at)

    ctx_group_at = MessageContext(
        platform="feishu",
        message_id="m2",
        chat_id="c1",
        sender_id="u1",
        text="像素奶图 20",
        chat_type="group",
        mentioned_bot=True,
    )
    assert feature.matches(ctx_group_at)

    ctx_p2p = MessageContext(
        platform="qq",
        message_id="m3",
        chat_id="c2",
        sender_id="u1",
        text="字符奶图",
        chat_type="p2p",
        mentioned_bot=False,
    )
    assert feature.matches(ctx_p2p)


class _DummyPredictor:
    device = "cpu"
    threshold = 0.5

    def predict_bytes(self, _data: bytes) -> Prediction:
        return Prediction(
            label="naiwa",
            confidence=0.95,
            accepted=True,
            probabilities={"nailong": 0.03, "naiwa": 0.95, "other": 0.02},
        )

    def predict_path(self, _path: Path) -> Prediction:
        return self.predict_bytes(b"")


class _FakeAdapter:
    def __init__(
        self,
        messages: list[Message],
        *,
        platform: str = "feishu",
        instance_id: str = "feishu-test",
    ) -> None:
        self.scope = IdentityScope(platform, instance_id)
        self._messages = messages
        self.handlers: dict[str, object] = {}
        self.sent: list[tuple[str, dict, dict | None]] = []

    def on(self, event: str, handler) -> None:
        self.handlers[event] = handler

    async def connect(self) -> None:
        on_message = self.handlers["message"]
        for message in self._messages:
            await on_message(message)  # type: ignore[misc]
        for _ in range(40):
            if len(self.sent) >= len(self._messages):
                break
            await asyncio.sleep(0.05)

    async def disconnect(self) -> None:
        return None

    async def send(self, chat_id: str, content: dict, options: dict | None = None) -> SendResult:
        self.sent.append((chat_id, content, options))
        return SendResult(success=True, message_id=f"sent-{len(self.sent)}")

    async def update_card(self, message_id: str, card: dict) -> SendResult:
        return SendResult(success=True, message_id=message_id)

    async def get_message(self, message_id: str):
        return None

    async def download_target(self, target):
        return None

    async def get_chat_members(self, chat_id: str):
        return []

    async def resolve(self, user_id: str, *, fallback: str = "") -> str:
        return fallback


def test_pixel_art_feature_end_to_end_feishu_and_qq(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.delenv("BOT_ADAPTERS_CONFIG", raising=False)
    args = bot_module.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.douyin_cookie_file = None
    args.random_push_probability = args.douyin_video_push_probability = 0

    async def scenario() -> None:
        store = BotStore(tmp_path)
        recorded = store.record_observation(
            image_bytes=_make_striped_png(),
            source_message_id="feishu-test:img-msg-1",
            chat_id="feishu-test:chat-1",
            chat_type="group",
            sender_id="feishu-test:u1",
            predicted_label="naiwa",
            confidence=0.96,
            accepted=True,
        )
        assert recorded.asset is not None

        predictor = SerializedPredictor(_DummyPredictor())  # type: ignore[arg-type]
        inference_dispatcher = InferenceDispatcher(predictor)
        work_scheduler = WorkScheduler(
            {"background": LaneConfig(concurrency=2, queue_capacity=16, timeout=10.0)}
        )
        services = BackendServices(
            store=store,
            predictor=predictor,
            inference_dispatcher=inference_dispatcher,
            work_scheduler=work_scheduler,
        )

        feishu = _FakeAdapter(
            [
                Message(
                    message_id="feishu-test:m-pixel",
                    chat_id="feishu-test:chat-1",
                    chat_type="group",
                    sender_id="feishu-test:u1",
                    sender_name="测试员",
                    body_text="像素化 20",
                    raw_content_type="text",
                    mentioned_bot=True,
                    reply_to_message_id="feishu-test:img-msg-1",
                )
            ],
            platform="feishu",
            instance_id="feishu-test",
        )
        qq = _FakeAdapter(
            [
                Message(
                    message_id="qq-test:m-pixel-qq",
                    chat_id="qq-test:chat-2",
                    chat_type="p2p",
                    sender_id="qq-test:u2",
                    sender_name="QQ奶友",
                    body_text="像素奶图",
                    raw_content_type="text",
                    mentioned_bot=False,
                )
            ],
            platform="qq",
            instance_id="qq-test",
        )

        await work_scheduler.start()
        try:
            await bot_module.run_adapter(args, feishu, services)  # type: ignore[arg-type]
            await bot_module.run_adapter(args, qq, services)  # type: ignore[arg-type]
        finally:
            await work_scheduler.close()
            await inference_dispatcher.close()

        assert len(feishu.sent) == 1
        _chat, payload, opts = feishu.sent[0]
        assert "card" in payload
        assert payload["card"]["schema"] == "2.0"
        assert "config" in payload["card"] and "color" in payload["card"]["config"]["style"]
        assert opts == {"reply_to": "feishu-test:m-pixel"}

        assert len(qq.sent) == 1
        assert "text" in qq.sent[0][1]
        assert "🟨" in qq.sent[0][1]["text"]

    asyncio.run(scenario())
