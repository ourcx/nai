from __future__ import annotations

import asyncio
import io
from datetime import date
from pathlib import Path

from PIL import Image

from nailong_classifier.adapters.base import IdentityScope, Message, SendResult
from nailong_classifier.application import bot as bot_module
from nailong_classifier.application.features.contest import parse_contest_request
from nailong_classifier.application.inference_dispatch import InferenceDispatcher
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.application.work_scheduler import LaneConfig, WorkScheduler
from nailong_classifier.classification.model import Prediction
from nailong_classifier.domain.contest import (
    CONTEST_DOC_URL,
    CONTEST_TRACKS,
    ContestDocumentWork,
    build_cheer_pitch,
    build_contest_overview_card,
    build_promo_card,
    build_work_showcase_card,
    get_contest_phase,
    pick_inspiration,
    resolve_track,
)
from nailong_classifier.persistence.storage import BotStore


def _make_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), (250, 210, 50)).save(buf, format="PNG")
    return buf.getvalue()


def test_contest_phases_and_cards() -> None:
    assert get_contest_phase(date(2026, 11, 27)).key == "preheat"
    assert get_contest_phase(date(2026, 11, 30)).key == "submission"
    assert get_contest_phase(date(2026, 12, 12)).key == "voting"
    assert get_contest_phase(date(2026, 12, 22)).key == "review"
    assert get_contest_phase(date(2026, 12, 25)).key == "awards"
    assert not get_contest_phase(date(2026, 12, 26)).active

    overview_card, overview_plain = build_contest_overview_card(
        date(2026, 11, 27),
        entry_count=3,
        track_counts={"gallery": 2, "arcade": 1},
    )
    assert overview_card["schema"] == "2.0"
    assert CONTEST_DOC_URL in overview_plain

    promo_card, promo_plain = build_promo_card(date(2026, 11, 27), mention_all=True)
    assert "<at id=all></at>" in promo_card["body"]["elements"][0]["content"]
    assert "停止内耗，开始奶耗" in promo_plain

    promo_card, promo_plain = build_promo_card(
        date(2026, 12, 3), submission_count=2, entry_count=1,
    )
    assert "赛道投稿已收到 **2** 件作品" in promo_card["body"]["elements"][0]["content"]
    assert "赛道投稿已收到 2 件作品" in promo_plain
    _, unavailable_plain = build_promo_card(date(2026, 12, 3), entry_count=None)
    assert "投稿数暂不可用" in unavailable_plain
    assert "0 件" not in unavailable_plain

    featured_card, featured_plain = build_work_showcase_card(
        entry_id=7,
        track_key="gallery",
        title="赛博荷塘",
        author_name="陶之",
        summary="霓虹雨夜抽象奶蛙",
        link_url=None,
        cheer_count=12,
        featured=True,
    )
    assert "优质作品冠名播放" in featured_card["header"]["title"]["content"]
    assert "陶之" in featured_card["header"]["title"]["content"]
    assert "冠名作者" in featured_card["body"]["elements"][0]["content"]
    assert "赛博荷塘" in featured_plain

    document_card, _ = build_work_showcase_card(
        entry_id=None,
        track_key="gallery",
        title="奶图漂流瓶",
        author_name="奶友",
        summary="",
        link_url=None,
        document_url="https://example.com/gallery#work",
        image_keys=("img_mock",),
    )
    assert document_card["body"]["elements"][1]["img_key"] == "img_mock"
    assert "https://example.com/gallery#work" in str(document_card)
    assert "打call None" not in str(document_card)

    track, idea_title, pitch = pick_inspiration("arcade")
    assert track.key == "arcade" and idea_title and pitch
    assert resolve_track("小游戏") is not None
    assert "陶之" in build_cheer_pitch(
        entry_id=7,
        track_key="gallery",
        title="赛博荷塘",
        author_name="陶之",
        summary="霓虹雨夜",
    )


def test_parse_contest_request_all_actions() -> None:
    assert parse_contest_request("奶蛙大赛").action == "overview"  # type: ignore[union-attr]
    promo = parse_contest_request("推广活动 @所有人")
    assert promo is not None and promo.action == "promo" and promo.mention_all

    insp = parse_contest_request("创作灵感 漫画")
    assert insp is not None and insp.action == "inspire" and insp.track_key == "comics"

    reg = parse_contest_request("登记作品 美术馆 赛博荷塘 霓虹奶蛙 https://example.com/art")
    assert reg is not None and reg.action == "register"
    assert reg.track_key == "gallery"
    assert reg.title == "赛博荷塘"
    assert reg.summary == "霓虹奶蛙"
    assert reg.link_url == "https://example.com/art"

    lst = parse_contest_request("作品列表 游戏厅")
    assert lst is not None and lst.action == "list" and lst.track_key == "arcade"

    show = parse_contest_request("展示作品 3")
    assert show is not None and show.action == "showcase" and show.entry_id == 3

    cheer = parse_contest_request("打call 3")
    assert cheer is not None and cheer.action == "cheer" and cheer.entry_id == 3

    pitch = parse_contest_request("帮我拉票 3")
    assert pitch is not None and pitch.action == "pitch" and pitch.entry_id == 3

    feat = parse_contest_request("标优质 3")
    assert feat is not None and feat.action == "feature" and feat.entry_id == 3

    spot = parse_contest_request("冠名播放 3")
    assert spot is not None and spot.action == "spotlight" and spot.entry_id == 3


def test_store_contest_entries_featured_cheers_and_broadcast_dedup(tmp_path: Path) -> None:
    store = BotStore(tmp_path)
    store.record_chat("chat-a", "group")
    store.record_chat("chat-b", "group")
    store.set_proactive_enabled("chat-b", False)

    pending = store.pending_contest_broadcast_targets("contest-promo:2026-11-27")
    assert pending == ["chat-a"]
    store.mark_contest_broadcast_sent("chat-a", "contest-promo:2026-11-27")
    assert store.pending_contest_broadcast_targets("contest-promo:2026-11-27") == []

    e1 = store.add_contest_entry(
        track_key="gallery",
        title="普通作品",
        author_name="小明",
        author_id="u1",
    )
    e2 = store.add_contest_entry(
        track_key="gallery",
        title="优质神作",
        author_name="小红",
        author_id="u2",
    )
    assert not e2.featured
    e2_feat = store.set_contest_entry_featured(e2.id, True)
    assert e2_feat is not None and e2_feat.featured

    # prefer_featured=True 优先命中已标记优质的作品
    for _ in range(5):
        picked = store.random_contest_entry(prefer_featured=True)
        assert picked is not None and picked.id == e2.id

    added1, total1 = store.cheer_contest_entry(e1.id, "u9", "2026-11-27")
    added2, total2 = store.cheer_contest_entry(e1.id, "u9", "2026-11-27")
    assert added1 is True and total1 == 1
    assert added2 is False and total2 == 1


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


class _ScriptAdapter:
    def __init__(self, messages: list[Message]) -> None:
        self.scope = IdentityScope("feishu", "feishu-contest")
        self._messages = messages
        self.handlers: dict[str, object] = {}
        self.sent: list[tuple[str, dict, dict | None]] = []
        self.doc_appends: list[dict] = []

    def on(self, event: str, handler) -> None:
        self.handlers[event] = handler

    async def connect(self) -> None:
        on_msg = self.handlers["message"]
        for idx, msg in enumerate(self._messages, start=1):
            await on_msg(msg)  # type: ignore[misc]
            for _ in range(40):
                if len(self.sent) >= idx:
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
        return fallback or "朱鑫浩"

    async def count_contest_submissions(self, wiki_tokens: tuple[str, ...]) -> dict[str, int]:
        assert wiki_tokens == tuple(track.wiki_token for track in CONTEST_TRACKS)
        counts = dict.fromkeys(wiki_tokens, 0)
        counts[wiki_tokens[0]] = counts[wiki_tokens[-1]] = 1
        return counts

    async def list_contest_submissions(self, wiki_tokens: tuple[str, ...]):
        assert wiki_tokens == tuple(track.wiki_token for track in CONTEST_TRACKS)
        works = {token: [] for token in wiki_tokens}
        works[wiki_tokens[0]].append(ContestDocumentWork(
            "doc_gallery", "gallery_work", "奶图漂流瓶", "奶友",
            None, "", None, ("gallery_image",),
        ))
        works[wiki_tokens[-1]].append(ContestDocumentWork(
            "doc_workshop", "workshop_work", "naiwa-pet", "奶友",
            None, "", "https://github.com/nwverse/naiwa-pet", (),
        ))
        for item in self.doc_appends:
            works[item["wiki_token"]].append(ContestDocumentWork(
                "doc_gallery", "registered_work", item["title"], item["author_name"],
                None, item["summary"], None, (),
            ))
        return works

    async def append_contest_entry(self, **kwargs):
        self.doc_appends.append(kwargs)
        return {
            "document_id": "doc_mock",
            "row_index": 2,
            "image_uploaded": bool(kwargs.get("image_path")),
        }


def test_contest_end_to_end_named_spotlight(tmp_path: Path, monkeypatch) -> None:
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
            image_bytes=_make_png(),
            source_message_id="feishu-contest:cover-1",
            chat_id="feishu-contest:c1",
            chat_type="group",
            sender_id="feishu-contest:u1",
            predicted_label="naiwa",
            confidence=0.95,
            accepted=True,
        )
        assert recorded.asset is not None

        predictor = SerializedPredictor(_DummyPredictor())  # type: ignore[arg-type]
        inference_dispatcher = InferenceDispatcher(predictor)
        work_scheduler = WorkScheduler(
            {"background": LaneConfig(concurrency=2, queue_capacity=32, timeout=10.0)}
        )
        services = BackendServices(
            store=store,
            predictor=predictor,
            inference_dispatcher=inference_dispatcher,
            work_scheduler=work_scheduler,
        )

        adapter = _ScriptAdapter([
            Message(
                message_id="feishu-contest:m1",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                sender_name="朱鑫浩",
                body_text="奶蛙大赛",
                raw_content_type="text",
                mentioned_bot=True,
            ),
            Message(
                message_id="feishu-contest:m2",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                sender_name="朱鑫浩",
                body_text="登记作品 美术馆 赛博荷塘夜游 抽象赛博奶蛙",
                raw_content_type="text",
                mentioned_bot=True,
                reply_to_message_id="feishu-contest:cover-1",
            ),
            Message(
                message_id="feishu-contest:m3",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                sender_name="朱鑫浩",
                body_text="标优质 1",
                raw_content_type="text",
                mentioned_bot=True,
            ),
            Message(
                message_id="feishu-contest:m4",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                sender_name="朱鑫浩",
                body_text="冠名播放 1",
                raw_content_type="text",
                mentioned_bot=True,
            ),
            Message(
                message_id="feishu-contest:m5",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                sender_name="朱鑫浩",
                body_text="打call 1",
                raw_content_type="text",
                mentioned_bot=True,
            ),
            Message(
                message_id="feishu-contest:m6",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                body_text="作品列表",
                raw_content_type="text",
                mentioned_bot=True,
            ),
            Message(
                message_id="feishu-contest:m7",
                chat_id="feishu-contest:c1",
                chat_type="group",
                sender_id="feishu-contest:u1",
                body_text="展示作品 造物局",
                raw_content_type="text",
                mentioned_bot=True,
            ),
        ])

        await work_scheduler.start()
        try:
            await bot_module.run_adapter(args, adapter, services)  # type: ignore[arg-type]
        finally:
            await work_scheduler.close()
            await inference_dispatcher.close()

        # m1: overview card, m2: register text, m3: feature text,
        # m4: spotlight card + cover image, m5: cheer text
        card_entries = [(payload, opts) for _c, payload, opts in adapter.sent if "card" in payload]
        images = [payload["image"] for _c, payload, _o in adapter.sent if "image" in payload]
        texts = [payload["text"] for _c, payload, _o in adapter.sent if "text" in payload]

        assert len(card_entries) == 3
        for payload, opts in card_entries:
            # 必须走奶龙专属横幅卡片，不折叠，且飞书卡片不带外层 reply_to 引用条
            assert "card_banner" in payload
            assert not (opts or {}).get("reply_to")
            card_str = str(payload["card"])
            assert "collapsible_panel" not in card_str
            assert payload["card"]["body"]["elements"][0]["tag"] == "interactive_container"

        assert "第一届奶蛙创作大赛" in str(card_entries[0][0]["card"])
        assert "赛道投稿：共 2 件" in str(card_entries[0][0]["card"])
        assert "**群内可展播作品**：2 件" in str(card_entries[0][0]["card"])
        assert "优质作品冠名播放" in str(card_entries[1][0]["card"])
        assert "朱鑫浩" in str(card_entries[1][0]["card"])
        workshop_card = str(card_entries[2][0]["card"])
        assert "naiwa-pet" in workshop_card
        assert "#workshop_work" in workshop_card
        assert "#None" not in workshop_card
        works_list = next(text for text in texts if "群内作品墙" in text)
        assert "奶图漂流瓶" in works_list and "naiwa-pet" in works_list
        assert works_list.count("赛博荷塘夜游") == 1
        assert len(images) == 1
        assert len(adapter.doc_appends) == 1
        assert adapter.doc_appends[0]["wiki_token"] == "XOTjwYbc3iGya2ktOQGc3MRYnsA"
        assert adapter.doc_appends[0]["title"] == "赛博荷塘夜游"
        assert adapter.doc_appends[0]["image_path"] is not None
        assert any("已自动填入【奶蛙美术馆】作品表格第 2 行（含封面图）" in t for t in texts)
        assert any("标记为【优质作品】" in t for t in texts)
        assert any("打 call 成功" in t for t in texts)

    asyncio.run(scenario())


def test_contest_document_client_fills_first_empty_table_row() -> None:
    import json
    from types import SimpleNamespace

    from nailong_classifier.integrations.contest_document import ContestDocumentClient

    calls: list[tuple[str, str, dict | None]] = []

    def _resp(data: dict):
        raw = SimpleNamespace(
            status_code=200,
            content=json.dumps({"code": 0, "data": data}).encode("utf-8"),
        )
        return SimpleNamespace(raw=raw, msg="ok")

    def _txt(bid: str, content: str) -> dict:
        return {
            "block_id": bid,
            "block_type": 2,
            "text": {"elements": [{"text_run": {"content": content}}]},
        }

    def _mention(bid: str, uid: str) -> dict:
        return {
            "block_id": bid,
            "block_type": 2,
            "text": {"elements": [{"mention_user": {"user_id": uid}}]},
        }

    blocks = [
        {"block_id": "doc1", "block_type": 1, "children": ["tbl1"]},
        {
            "block_id": "tbl1",
            "block_type": 31,
            "table": {
                "property": {"row_size": 3, "column_size": 4},
                "cells": [
                    "h0", "h1", "h2", "h3",
                    "r1c0", "r1c1", "r1c2", "r1c3",
                    "r2c0", "r2c1", "r2c2", "r2c3",
                ],
            },
        },
        # row 1 already occupied
        {"block_id": "r1c0", "block_type": 32, "children": ["r1c0_p"]},
        _txt("r1c0_p", "已有作品"),
        {"block_id": "r1c1", "block_type": 32, "children": ["r1c1_p"]},
        _mention("r1c1_p", "ou_old"),
        {"block_id": "r1c2", "block_type": 32, "children": ["r1c2_p"]},
        _txt("r1c2_p", "旧灵感"),
        {"block_id": "r1c3", "block_type": 32, "children": ["r1c3_v"]},
        {"block_id": "r1c3_v", "block_type": 40},
        # row 2 empty in cols 0..2, ISV vote block in col 3
        {"block_id": "r2c0", "block_type": 32, "children": ["r2c0_p"]},
        _txt("r2c0_p", ""),
        {"block_id": "r2c1", "block_type": 32, "children": ["r2c1_p"]},
        _txt("r2c1_p", ""),
        {"block_id": "r2c2", "block_type": 32, "children": ["r2c2_p"]},
        _txt("r2c2_p", ""),
        {"block_id": "r2c3", "block_type": 32, "children": ["r2c3_v"]},
        {"block_id": "r2c3_v", "block_type": 40},
    ]

    class FakeClient:
        async def arequest(self, req):
            calls.append((str(req.http_method), str(req.uri), req.body))
            if "get_node" in req.uri:
                return _resp({"node": {"obj_token": "doc1", "obj_type": "docx"}})
            if req.uri.endswith("/blocks"):
                return _resp({"items": blocks, "has_more": False})
            return _resp({})

    async def scenario() -> dict:
        client = ContestDocumentClient(FakeClient())  # type: ignore[arg-type]
        wiki_token = CONTEST_TRACKS[0].wiki_token
        assert await client.count_entries((wiki_token,)) == {wiki_token: 1}
        work, = (await client.list_entries((wiki_token,)))[wiki_token]
        assert (work.title, work.anchor, work.author_open_id) == ("已有作品", "r1c0_p", "ou_old")
        result = await client.append_entry(
            wiki_token=wiki_token,
            entry_id=1,
            track_name="奶蛙美术馆",
            title="赛博荷塘",
            author_name="朱鑫浩",
            author_open_id="ou_12345",
            summary="霓虹奶蛙",
            link_url="https://example.com/frog",
        )
        # 模拟飞书表已保存一个仅有图片的作品，预置投票组件本身不算投稿。
        blocks_by_id = {b["block_id"]: b for b in blocks}
        blocks_by_id["r2c0"]["children"].append("r2c0_img")
        blocks.append({"block_id": "r2c0_img", "block_type": 27})
        assert await client.count_entries((wiki_token,)) == {wiki_token: 2}
        return result

    result = asyncio.run(scenario())
    assert result == {"document_id": "doc1", "row_index": 2, "image_uploaded": False}
    patch_bodies = [body for _m, uri, body in calls if uri.endswith("/:block_id")]
    assert len(patch_bodies) == 3
    # Col 0: title + link
    assert "《赛博荷塘》" in str(patch_bodies[0])
    assert "https://example.com/frog" in str(patch_bodies[0])
    # Col 1: @mention_user
    assert patch_bodies[1] == {
        "update_text_elements": {"elements": [{"mention_user": {"user_id": "ou_12345"}}]}
    }
    # Col 2: inspiration
    assert patch_bodies[2] == {
        "update_text_elements": {"elements": [{"text_run": {"content": "霓虹奶蛙"}}]}
    }
