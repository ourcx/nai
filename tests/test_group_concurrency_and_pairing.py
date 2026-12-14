from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

import nailong_classifier.adapters.feishu as feishu
import nailong_classifier.application.bot as bot
from nailong_classifier.adapters.base import (
    ErrorCode,
    IdentityScope,
    ImageTarget,
    Message,
    SendError,
    SendResult,
)
from nailong_classifier.application.context import MessageContext
from nailong_classifier.application.features.stickers import parse_sticker_request
from nailong_classifier.application.inference_dispatch import InferenceDispatcher
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.application.sticker_search import StickerSearchService
from nailong_classifier.domain.milk_family import (
    COLD_REPLIES,
    choose_relevant_milk_partner,
    milk_pair_relevance,
)
from nailong_classifier.persistence.storage import BotStore


def _make_png(color: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color).save(buf, format="PNG")
    return buf.getvalue()


def test_feishu_adapter_disables_cross_message_batching_and_unpacks_batches(monkeypatch) -> None:
    captured_kwargs: dict = {}

    class FakeChannel:
        def __init__(self, **kwargs):
            captured_kwargs.update(kwargs)
            self.client = SimpleNamespace()
            self.handlers = {}

        def on(self, event, handler):
            self.handlers[event] = handler

        def on_raw_event(self, event, handler):
            self.handlers[event] = handler

        async def connect(self):
            pass

    monkeypatch.setattr(feishu, "FeishuChannel", FakeChannel)
    adapter = feishu.FeishuAdapter(
        IdentityScope("feishu", "concurrency-test"),
        app_id="app",
        app_secret="secret",
    )
    safety = captured_kwargs["safety"]
    assert safety.text_batch.delay_ms == 0
    assert safety.chat_queue.enabled is True
    assert safety.chat_queue.merge_while_busy is False

    received: list[Message] = []

    async def on_msg(msg: Message) -> None:
        received.append(msg)

    adapter.on("message", on_msg)

    def make_native(mid: str, sender: str, text: str):
        return SimpleNamespace(
            message_id=mid,
            chat_id="oc_group",
            chat_type="group",
            sender_id=sender,
            sender_name=sender,
            sender_is_bot=False,
            mentioned_bot=True,
            body_text=text,
            content_text=text,
            raw_content_type="text",
            reply_to_message_id=None,
            resources=[],
            mentions=[],
            raw={},
        )

    m1 = make_native("m1", "u1", "第一条")
    m2 = make_native("m2", "u2", "第二条")
    merged = make_native("m2", "u2", "第一条\n\n第二条")
    merged.batched_sources = [m1, m2]

    async def run() -> None:
        adapter._loop = asyncio.get_running_loop()
        await adapter.channel.handlers["message"](merged)

    asyncio.run(run())
    assert [(m.sender_name, m.body_text) for m in received] == [
        ("u1", "第一条"),
        ("u2", "第二条"),
    ]


def test_group_concurrent_messages_serialize_strictly_without_interleaving(
    tmp_path: Path, monkeypatch
) -> None:
    scope = IdentityScope("feishu", "serial-test")
    store = BotStore(tmp_path)
    timeline: list[tuple[str, str]] = []
    sent: list[tuple[str, dict, dict | None]] = []

    class SlowAdapter:
        def __init__(self) -> None:
            self.scope = scope
            self.handlers = {}

        def on(self, event, handler) -> None:
            self.handlers[event] = handler

        async def get_chat_members(self, chat_id: str):
            return []

        async def send(self, chat_id: str, content: dict, options: dict | None = None):
            reply_to = (options or {}).get("reply_to", "")
            timeline.append(("send_start", reply_to))
            await asyncio.sleep(0.03)
            sent.append((chat_id, content, options))
            timeline.append(("send_end", reply_to))
            return SendResult(True, message_id=f"resp-{len(sent)}")

        async def connect(self) -> None:
            msg_a = Message(
                message_id=scope.key("message", "msg-a"),
                chat_id=scope.key("chat", "group-1"),
                chat_type="group",
                sender_id=scope.key("user", "user-a"),
                sender_name="张三",
                mentioned_bot=True,
                body_text="语录",
            )
            msg_b = Message(
                message_id=scope.key("message", "msg-b"),
                chat_id=scope.key("chat", "group-1"),
                chat_type="group",
                sender_id=scope.key("user", "user-b"),
                sender_name="李四",
                mentioned_bot=True,
                body_text="语录",
            )
            await asyncio.gather(
                self.handlers["message"](msg_a),
                self.handlers["message"](msg_b),
            )

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.delenv("BOT_ADAPTERS_CONFIG", raising=False)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.douyin_cookie_file = None
    args.random_push_probability = args.douyin_video_push_probability = 0

    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.5))
    inference = InferenceDispatcher(predictor)
    services = BackendServices(predictor, store, inference_dispatcher=inference)

    async def run() -> None:
        try:
            await bot.run_adapter(args, SlowAdapter(), services)
        finally:
            await inference.close()

    asyncio.run(run())
    assert len(sent) == 2
    assert timeline == [
        ("send_start", scope.key("message", "msg-a")),
        ("send_end", scope.key("message", "msg-a")),
        ("send_start", scope.key("message", "msg-b")),
        ("send_end", scope.key("message", "msg-b")),
    ]


def test_cold_shoulder_never_swallows_silently_and_addressed_fallback_replies_cold(
    tmp_path: Path, monkeypatch
) -> None:
    scope = IdentityScope("feishu", "cold-test")
    store = BotStore(tmp_path)
    sent: list[dict] = []

    class FakeAdapter:
        def __init__(self) -> None:
            self.scope = scope
            self.handlers = {}

        def on(self, event, handler) -> None:
            self.handlers[event] = handler

        async def get_chat_members(self, chat_id: str):
            return []

        async def send(self, chat_id: str, content: dict, options: dict | None = None):
            sent.append(content)
            return SendResult(True, message_id=f"r-{len(sent)}")

        async def connect(self) -> None:
            # 1) 娱乐命令触发冷暴力分支时必须发冷暴力，不再 50% 静默吞消息。
            await self.handlers["message"](Message(
                message_id=scope.key("message", "cold-1"),
                chat_id=scope.key("chat", "group-1"),
                chat_type="group",
                sender_id=scope.key("user", "user-1"),
                sender_name="王小明",
                mentioned_bot=True,
                body_text="随机奶图",
            ))

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.delenv("BOT_ADAPTERS_CONFIG", raising=False)
    monkeypatch.setattr(bot.secrets, "randbelow", lambda _: 0)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.douyin_cookie_file = None
    args.random_push_probability = args.douyin_video_push_probability = 0

    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.5))
    inference = InferenceDispatcher(predictor)
    services = BackendServices(predictor, store, inference_dispatcher=inference)

    async def run() -> None:
        try:
            await bot.run_adapter(args, FakeAdapter(), services)
        finally:
            await inference.close()

    asyncio.run(run())
    assert len(sent) == 1
    assert sent[0]["text"] in COLD_REPLIES


def test_sticker_search_skips_failed_candidate_and_feishu_download_falls_back(
    tmp_path: Path, monkeypatch
) -> None:
    store = BotStore(tmp_path)
    first = store.register_seed(_make_png("green"), "naiwa")
    first = store.set_asset_description(first.id, "奶蛙开心大笑", source="manual")
    second = store.register_seed(_make_png("blue"), "naiwa")
    second = store.set_asset_description(second.id, "奶蛙开心大笑", source="manual")

    attempted: list[int] = []

    async def flaky_deliver(ctx, item, caption) -> bool:
        attempted.append(item.id)
        return item.id == second.id

    async def run_search() -> None:
        service = StickerSearchService(store, flaky_deliver)
        ctx = MessageContext(
            platform="feishu",
            message_id="m-1",
            chat_id="group-a",
            sender_id="user-a",
            text="找图 开心",
            chat_type="group",
            mentioned_bot=True,
        )
        plan = await service.handle(ctx, parse_sticker_request("找图 开心"))
        assert plan.handled is True
        assert plan.messages == ()
        assert attempted == [first.id, second.id]
        assert service.sessions[("group-a", "user-a")].last_asset_id == second.id

    asyncio.run(run_search())

    # FeishuAdapter.download_target 在 message_resource 失败时回退独立图片接口。
    download_calls: list[tuple[str | None, str]] = []

    class FakeChannel:
        client = SimpleNamespace()

        def __init__(self, **_kwargs):
            pass

        async def download_resource(self, file_key, resource_type="image", message_id=None):
            download_calls.append((message_id, resource_type))
            if message_id is None and resource_type == "image":
                return b"ok-bytes"
            return None

    monkeypatch.setattr(feishu, "FeishuChannel", FakeChannel)
    adapter = feishu.FeishuAdapter(
        IdentityScope("feishu", "dl-test"),
        app_id="app",
        app_secret="secret",
    )
    target = ImageTarget(
        message_id=adapter.scope.key("message", "om_123"),
        file_key="img_v3_abc",
        resource_type="image",
        reason="resolved",
    )
    data = asyncio.run(adapter.download_target(target))
    assert data == b"ok-bytes"
    assert download_calls == [("om_123", "image"), (None, "image")]


def test_milk_pair_prefers_name_and_milk_name_relevance(tmp_path: Path) -> None:
    high = milk_pair_relevance("张小明", "奶龙大侠", "张小红", "奶龙鸡腿护卫")
    low = milk_pair_relevance("张小明", "奶龙大侠", "欧阳铁柱", "冰美式")
    assert high > low

    cross = milk_pair_relevance("小鱼", "奶猫", "陈大锤", "奶鱼")
    unrelated = milk_pair_relevance("小鱼", "奶猫", "陈大锤", "砖头")
    assert cross > unrelated

    store = BotStore(tmp_path)
    store.record_milk_family_member("u-me", display_name="张小明", chat_id="chat-1")
    store.assign_milk_name("u-me", original_name="张小明", milk_name="奶龙大侠")

    store.record_milk_family_member("u-match", display_name="张小红", chat_id="chat-1")
    store.assign_milk_name("u-match", original_name="张小红", milk_name="奶龙鸡腿护卫")

    for index in range(8):
        uid = f"u-other-{index}"
        store.record_milk_family_member(uid, display_name=f"无关路人{index}", chat_id="chat-1")
        store.assign_milk_name(uid, original_name=f"无关路人{index}", milk_name=f"铁块{index}")

    hits = 0
    for _ in range(20):
        chosen, compatibility = choose_relevant_milk_partner(
            "张小明",
            "奶龙大侠",
            [
                ("u-match", "张小红", "奶龙鸡腿护卫"),
                *((f"u-other-{i}", f"无关路人{i}", f"铁块{i}") for i in range(8)),
            ],
        )
        if chosen == "u-match":
            hits += 1
            assert compatibility >= 65
    assert hits >= 12

    pair = store.daily_milk_pair(
        "chat-1", "u-me", name_options=lambda name: (f"{name}奶",),
    )
    assert pair is not None
    assert 1 <= pair["compatibility"] <= 100
