from __future__ import annotations

import asyncio
from argparse import Namespace
from pathlib import Path

from PIL import Image

from nailong_classifier.adapters.base import (
    IdentityScope,
    Mention,
    Message,
    SendResult,
)
from nailong_classifier.application.bot import run_adapter
from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.features.milk_network import MilkNetworkFeature
from nailong_classifier.application.features.speech import SpeechFeature
from nailong_classifier.application.features.sticker_dub import StickerDubFeature
from nailong_classifier.application.inference_dispatch import InferenceDispatcher
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.classification.model import Prediction
from nailong_classifier.domain.milk_family import (
    build_sticker_dub_line,
    build_voice_callout_line,
    build_voice_cold_line,
    build_voice_praise_line,
)
from nailong_classifier.integrations.speech import SpeechAudio
from nailong_classifier.persistence.storage import BotStore


class FakeSpeechClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def synthesize(self, text: str, *, voice: str = "nailong") -> SpeechAudio:
        self.calls.append((voice, text))
        return SpeechAudio(
            wav=b"RIFFfakewav",
            opus=b"OggSfakeopus",
            duration_ms=1500,
        )


class DummyPredictor:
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


class FakeAdapter:
    def __init__(self, platform: str = "feishu", instance_id: str = "feishu-test") -> None:
        self.scope = IdentityScope(platform, instance_id)
        self.handlers: dict[str, object] = {}
        self.sent: list[tuple[str, dict, dict | None]] = []

    def on(self, event: str, handler) -> None:
        self.handlers[event] = handler

    async def connect(self) -> None:
        return None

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


def _make_args(tmp_path: Path) -> Namespace:
    return Namespace(
        state_dir=tmp_path,
        threshold=0.5,
        doubao_threshold=0.3,
        max_reply_count=0,
        hdr_probability=0.0,
        hdr_peak_nits=800.0,
        chain_cooldown_seconds=0,
        chain_similarity_threshold=0.0,
        douyin_cookie_file=None,
        speech_enabled=True,
        catalog_doc_url=None,
        web_base_url=None,
        sticker_bitable_url=None,
    )


def _make_image_bytes() -> bytes:
    import io
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (120, 200, 90)).save(buf, format="PNG")
    return buf.getvalue()


def test_speech_feature_parses_cold_praise_callout():
    async def noop(ctx, req):
        return None

    feature = SpeechFeature(noop)

    cold_ctx = MessageContext(
        platform="feishu",
        message_id="m1",
        chat_id="c1",
        sender_id="u1",
        chat_type="group",
        mentioned_bot=True,
        text="奶蛙冷暴力 @张三",
        mentions=(MentionRef(user_id="u2", name="张三", is_bot=False),),
    )
    req = feature._request_for(cold_ctx)
    assert req is not None
    assert req.mode == "cold"
    assert req.voice == "naiwa"
    assert req.target_user_id == "u2"
    assert req.target_name == "张三"

    praise_ctx = MessageContext(
        platform="feishu",
        message_id="m2",
        chat_id="c1",
        sender_id="u1",
        chat_type="group",
        mentioned_bot=True,
        text="语音夸夸 @李四",
        mentions=(MentionRef(user_id="u3", name="李四", is_bot=False),),
    )
    req2 = feature._request_for(praise_ctx)
    assert req2 is not None
    assert req2.mode == "praise"
    assert req2.target_user_id == "u3"

    callout_ctx = MessageContext(
        platform="feishu",
        message_id="m3",
        chat_id="c1",
        sender_id="u1",
        chat_type="group",
        mentioned_bot=True,
        text="帮我催 @王五 写代码",
        mentions=(MentionRef(user_id="u4", name="王五", is_bot=False),),
    )
    req3 = feature._request_for(callout_ctx)
    assert req3 is not None
    assert req3.mode == "callout"
    assert req3.target_user_id == "u4"
    assert req3.reason == "写代码"

    bare_ctx = MessageContext(
        platform="feishu",
        message_id="m4",
        chat_id="c1",
        sender_id="u1",
        chat_type="group",
        mentioned_bot=True,
        text="喊",
    )
    assert feature._request_for(bare_ctx) is None


def test_sticker_dub_feature_and_domain_line():
    async def noop(ctx, req):
        return None

    feature = StickerDubFeature(noop)
    ctx = MessageContext(
        platform="feishu",
        message_id="m1",
        chat_id="c1",
        sender_id="u1",
        chat_type="group",
        mentioned_bot=True,
        text="奶蛙配音",
    )
    req = feature._request_for(ctx)
    assert req is not None
    assert req.voice_override == "naiwa"

    line = build_sticker_dub_line(
        label="naiwa",
        description="这是一张一只奶蛙翻白眼无语的表情包。",
        voice="naiwa",
    )
    assert "翻白眼" in line
    assert "呱" in line

    fallback = build_sticker_dub_line(label="nailong", description=None, voice="nailong")
    assert fallback
    assert "奶" in fallback or "鸡腿" in fallback or "表情" in fallback


def test_milk_network_feature_and_store_queries(tmp_path: Path):
    store = BotStore(tmp_path)
    chat_id = "chat-net"
    store.record_milk_family_members(
        [("u1", "张奶龙"), ("u2", "张小蛙"), ("u3", "王豆奶")],
        chat_id=chat_id,
    )
    store.assign_milk_name("u1", original_name="张奶龙", milk_name="奶龙仔")
    store.assign_milk_name("u2", original_name="张小蛙", milk_name="奶蛙仔")
    store.assign_milk_name("u3", original_name="王豆奶", milk_name="奶豆包")

    chat_h = store.identity_hash(chat_id)
    u1_h = store.identity_hash("u1")
    u2_h = store.identity_hash("u2")
    u3_h = store.identity_hash("u3")
    with store._connect() as conn:
        conn.executemany(
            "INSERT INTO milk_daily_pairs VALUES (?, ?, ?, ?, ?, ?)",
            [
                (chat_h, u1_h, "2026-11-25", u2_h, 92, 0),
                (chat_h, u2_h, "2026-11-25", u1_h, 95, 0),
                (chat_h, u1_h, "2026-11-26", u2_h, 88, 0),
                (chat_h, u1_h, "2026-11-27", u3_h, 76, 0),
            ],
        )

    board = store.milk_pair_leaderboard(chat_id)
    assert board["total_records"] == 4
    assert board["top_pairs"][0]["pair_count"] == 3
    assert board["top_pairs"][0]["mutual_days"] == 1
    assert board["most_loyal"]["name"] == "奶龙仔"
    assert board["most_varied"]["name"] == "奶龙仔"

    affinity = store.milk_pair_affinity(chat_id, "u1", "u2")
    assert affinity["total_pairs"] == 3
    assert affinity["mutual_days"] == 1
    assert affinity["a_to_b"] == 2
    assert affinity["b_to_a"] == 1
    assert affinity["tier"] == "双向奔赴奶搭子"

    genealogy = store.milk_family_genealogy(chat_id, "u1")
    assert genealogy["total_records"] == 4
    assert genealogy["distinct_partners"] == 2
    assert genealogy["partners"][0]["partner_name"] == "奶蛙仔"
    assert genealogy["top_admirer"]["name"] == "奶蛙仔"

    async def noop(ctx, req):
        return None

    feature = MilkNetworkFeature(noop)
    c_board = MessageContext(
        platform="feishu", message_id="m1", chat_id=chat_id, sender_id="u1",
        chat_type="group", mentioned_bot=True, text="奶CP榜",
    )
    assert feature._request_for(c_board).action == "leaderboard"
    c_gen = MessageContext(
        platform="feishu", message_id="m2", chat_id=chat_id, sender_id="u1",
        chat_type="group", mentioned_bot=True, text="我的奶族谱",
    )
    assert feature._request_for(c_gen).action == "genealogy"
    c_aff = MessageContext(
        platform="feishu", message_id="m3", chat_id=chat_id, sender_id="u1",
        chat_type="group", mentioned_bot=True, text="我和 @张小蛙 缘分",
        mentions=(MentionRef(user_id="u2", name="张小蛙", is_bot=False),),
    )
    aff_req = feature._request_for(c_aff)
    assert aff_req.action == "affinity"
    assert aff_req.target_user_id == "u2"


def test_end_to_end_voice_dub_and_network_in_run_adapter(tmp_path: Path, monkeypatch):
    import nailong_classifier.application.bot as bot

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.delenv("BOT_ADAPTERS_CONFIG", raising=False)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.douyin_cookie_file = None
    args.random_push_probability = args.douyin_video_push_probability = 0

    store = BotStore(tmp_path)
    chat_id = "bot:v1:feishu:feishu-test:chat:c1"
    u1 = "bot:v1:feishu:feishu-test:user:u1"
    u2 = "bot:v1:feishu:feishu-test:user:u2"
    store.record_milk_family_members([(u1, "小明"), (u2, "小红")], chat_id=chat_id)
    store.assign_milk_name(u1, original_name="小明", milk_name="奶明")
    store.assign_milk_name(u2, original_name="小红", milk_name="奶红")

    img_bytes = _make_image_bytes()
    recorded = store.record_observation(
        image_bytes=img_bytes,
        source_message_id="bot:v1:feishu:feishu-test:msg:img1",
        chat_id=chat_id,
        chat_type="group",
        sender_id=u1,
        predicted_label="naiwa",
        confidence=0.96,
        accepted=True,
    )
    store.set_asset_description(
        recorded.asset.id,
        "一只奶蛙翻白眼表示无语",
        source="manual",
    )
    store.daily_milk_pair(chat_id, u1, name_options=lambda _: ("奶红",))

    from nailong_classifier.application.dispatch import SpeechDispatcher
    from nailong_classifier.application.work_scheduler import LaneConfig, OverloadPolicy, WorkScheduler
    from nailong_classifier.integrations.speech import SpeechRequestLimiter

    clock_now = [100.0]
    speech_client = FakeSpeechClient()
    speech_dispatcher = SpeechDispatcher(speech_client)
    work_scheduler = WorkScheduler(
        {
            "background": LaneConfig(
                concurrency=2,
                queue_capacity=8,
                timeout=10.0,
                overload_policy=OverloadPolicy.DEGRADE_TEXT,
            ),
        }
    )
    predictor = SerializedPredictor(DummyPredictor())
    inference_dispatcher = InferenceDispatcher(predictor)
    services = BackendServices(
        predictor,
        store,
        speech_client=speech_client,
        speech_dispatcher=speech_dispatcher,
        speech_limiter=SpeechRequestLimiter(clock=lambda: clock_now[0]),
        inference_dispatcher=inference_dispatcher,
        work_scheduler=work_scheduler,
    )

    class ScenarioAdapter(FakeAdapter):
        async def connect(self) -> None:
            on_message = self.handlers["message"]

            # 1. 语音喊人
            await on_message(Message(
                message_id="bot:v1:feishu:feishu-test:msg:call1",
                chat_id=chat_id,
                chat_type="group",
                sender_id=u1,
                sender_name="小明",
                raw_content_type="text",
                content_text="帮我催 @小红 写代码",
                mentioned_bot=True,
                mentions=[Mention(user_id=u2, name="小红")],
            ))
            await asyncio.sleep(0.15)
            assert any("奶红" in call[1] and "写代码" in call[1] for call in speech_client.calls)
            assert any("audio" in content for _, content, _ in self.sent)

            # 1b. 飞书漏标机器人 is_bot=False 时，语音夸夸仍准确夸被 @ 的群友，而不是夸机器人自己
            clock_now[0] += 60.0
            before_praise_calls = len(speech_client.calls)
            await on_message(Message(
                message_id="bot:v1:feishu:feishu-test:msg:praise1",
                chat_id=chat_id,
                chat_type="group",
                sender_id=u1,
                sender_name="小明",
                raw_content_type="text",
                content_text="语言夸夸 @小红",
                mentioned_bot=True,
                mentions=(
                    Mention(user_id="bot:v1:feishu:feishu-test:user:bot", name="我是奶龙 naiva", is_bot=False),
                    Mention(user_id=u2, name="小红", is_bot=False),
                ),
            ))
            await asyncio.sleep(0.15)
            assert len(speech_client.calls) > before_praise_calls
            assert "奶红" in speech_client.calls[-1][1]
            assert "我是奶龙" not in speech_client.calls[-1][1]

            # 2. 奶图配音（不回复图片时随机发一张奶图 + 配音）
            clock_now[0] += 60.0
            before_calls = len(speech_client.calls)
            before_sent_dub = len(self.sent)
            await on_message(Message(
                message_id="bot:v1:feishu:feishu-test:msg:dub_random",
                chat_id=chat_id,
                chat_type="group",
                sender_id=u2,
                sender_name="小红",
                raw_content_type="text",
                content_text="奶图配音",
                mentioned_bot=True,
            ))
            await asyncio.sleep(0.15)
            assert len(speech_client.calls) > before_calls
            assert any("image" in content for _, content, _ in self.sent[before_sent_dub:])
            assert any("audio" in content for _, content, _ in self.sent[before_sent_dub:])
            dub_voice, dub_text = speech_client.calls[-1]
            assert dub_voice == "naiwa"
            assert "翻白眼" in dub_text

            # 2b. 奶图配音（回复已收录奶蛙图）
            clock_now[0] += 60.0
            before_calls = len(speech_client.calls)
            await on_message(Message(
                message_id="bot:v1:feishu:feishu-test:msg:dub1",
                chat_id=chat_id,
                chat_type="group",
                sender_id=u2,
                sender_name="小红",
                raw_content_type="text",
                content_text="奶图配音",
                mentioned_bot=True,
                reply_to_message_id="bot:v1:feishu:feishu-test:msg:img1",
            ))
            await asyncio.sleep(0.15)
            assert len(speech_client.calls) > before_calls
            dub_voice, dub_text = speech_client.calls[-1]
            assert dub_voice == "naiwa"
            assert "翻白眼" in dub_text

            # 3. 奶家人关系网：奶CP榜 & 查缘分
            before_sent = len(self.sent)
            await on_message(Message(
                message_id="bot:v1:feishu:feishu-test:msg:cp1",
                chat_id=chat_id,
                chat_type="group",
                sender_id=u1,
                sender_name="小明",
                raw_content_type="text",
                content_text="奶CP榜",
                mentioned_bot=True,
            ))
            await on_message(Message(
                message_id="bot:v1:feishu:feishu-test:msg:aff1",
                chat_id=chat_id,
                chat_type="group",
                sender_id=u1,
                sender_name="小明",
                raw_content_type="text",
                content_text="我和 @小红 缘分",
                mentioned_bot=True,
                mentions=[Mention(user_id=u2, name="小红")],
            ))
            await asyncio.sleep(0.1)
            new_messages = self.sent[before_sent:]
            assert any("奶家人关系网" in str(content) for _, content, _ in new_messages)
            assert any("奶缘分档案" in str(content) for _, content, _ in new_messages)

    async def scenario():
        speech_dispatcher.start()
        await work_scheduler.start()
        try:
            await run_adapter(args, ScenarioAdapter(), services)
        finally:
            await work_scheduler.close()
            await speech_dispatcher.close()
            await inference_dispatcher.close()

    asyncio.run(scenario())


def test_voice_line_generators_non_empty():
    assert build_voice_cold_line()
    assert "小王" in build_voice_cold_line("小王")
    assert "小王" in build_voice_praise_line("小王")
    assert "小王" in build_voice_callout_line("小王", "吃饭")
    assert "吃饭" in build_voice_callout_line("小王", "吃饭")
    assert "小王" in build_voice_callout_line("小王")


def test_praise_with_unflagged_bot_mention_and_nickname_text():
    """飞书不标 is_bot 且正文 @ 显示的是群昵称、无空格时，仍应识别目标用户。"""
    async def noop(ctx, req):
        return None

    feature = SpeechFeature(noop)
    ctx = MessageContext(
        platform="feishu", message_id="m1", chat_id="c1", sender_id="u1",
        chat_type="group", mentioned_bot=True, text="语音夸夸@斜眼奶蛙",
        mentions=(
            MentionRef(user_id="bot", name="我是奶龙 naiva", is_bot=False),
            MentionRef(user_id="u9", name="付芸辉", is_bot=False),
        ),
    )
    req = feature._request_for(ctx)
    assert req is not None and req.mode == "praise"
    assert req.target_user_id == "u9"


def test_rough_intent_recognition():
    from nailong_classifier.application.features.intent import detect_intent

    assert detect_intent("奶龙帮我夸他两句", has_target=True).name == "praise"
    assert detect_intent("用语言阴阳一下", has_target=True).name == "cold"
    assert detect_intent("帮我喊他出来", has_target=True).name == "callout"
    assert detect_intent("给这张图来个配音", has_target=False).name == "dub"
    assert detect_intent("看看群里的CP榜", has_target=False).name == "leaderboard"
    assert detect_intent("我们俩合不合", has_target=True).name == "affinity"
    # 普通聊天不应误触发
    assert detect_intent("今天天气真好我夸一下自己", has_target=False) is None
    assert detect_intent("我想找个地方吃饭", has_target=False) is None
    assert detect_intent("这个需求太长了" * 5 + "夸", has_target=True) is None


def test_rough_intent_in_features():
    async def noop(ctx, req):
        return None

    feature = SpeechFeature(noop)
    ctx = MessageContext(
        platform="feishu", message_id="m", chat_id="c", sender_id="u1",
        chat_type="group", mentioned_bot=True, text="奶蛙帮我夸夸他吧 @小红",
        mentions=(MentionRef(user_id="u2", name="小红", is_bot=False),),
    )
    req = feature._request_for(ctx)
    assert req is not None and req.mode == "praise" and req.voice == "naiwa"
    assert req.target_user_id == "u2"

    dub = StickerDubFeature(noop)
    dctx = MessageContext(
        platform="feishu", message_id="m", chat_id="c", sender_id="u1",
        chat_type="group", mentioned_bot=True, text="奶龙来个配音",
    )
    assert dub._request_for(dctx).voice_override == "nailong"
