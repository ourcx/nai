from __future__ import annotations

from datetime import datetime
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image
from starlette.testclient import TestClient

from nailong_classifier.application.bot import should_broadcast_annual_report
from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.features.annual_report import (
    AnnualReportFeature,
    parse_annual_report_request,
)
from nailong_classifier.domain.annual_report import (
    build_annual_web_url,
    build_group_annual_card,
    build_group_annual_speech_line,
    build_personal_annual_card,
    build_personal_annual_speech_line,
    decode_annual_token,
    encode_annual_token,
    format_group_report_text,
    format_personal_report_text,
)
from nailong_classifier.imaging.annual_report_poster import (
    render_group_annual_poster,
    render_personal_annual_poster,
)
from nailong_classifier.persistence.storage import BotStore
from nailong_classifier.web.app import create_app


def _make_sample_png(color: tuple[int, int, int] = (255, 190, 60)) -> bytes:
    img = Image.new("RGB", (120, 120), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _seed_annual_store(tmp_path: Path) -> tuple[BotStore, str, str]:
    store = BotStore(tmp_path)
    chat_id = "oc_annual_group_1"
    user_a = "ou_user_a"
    user_b = "ou_user_b"
    user_c = "ou_user_c"

    store.record_chat(chat_id, "group")
    store.record_milk_family_members(
        [(user_a, "阿龙"), (user_b, "小蛙"), (user_c, "奶新人")],
        chat_id=chat_id,
    )
    chat_hash = store.identity_hash(chat_id)
    hash_a = store.identity_hash(user_a)
    hash_b = store.identity_hash(user_b)
    hash_c = store.identity_hash(user_c)

    # 写入测试图片与资产/观测/社交数据
    img_nl = _make_sample_png((255, 180, 40))
    img_nw = _make_sample_png((60, 180, 90))
    (store.assets_dir / "nl_1.png").write_bytes(img_nl)
    (store.assets_dir / "nw_1.png").write_bytes(img_nw)

    with store._connect() as conn:
        conn.execute(
            "INSERT INTO milk_names (user_hash, original_name, milk_name, assigned_at) VALUES (?, ?, ?, ?)",
            (hash_a, "阿龙", "奶霸王", "2026-02-01T10:00:00+08:00"),
        )
        conn.execute(
            "INSERT INTO milk_names (user_hash, original_name, milk_name, assigned_at) VALUES (?, ?, ?, ?)",
            (hash_b, "小蛙", "奶荷叶", "2026-02-02T10:00:00+08:00"),
        )
        conn.execute(
            "INSERT INTO milk_kinships (chat_hash, newcomer_hash, inviter_hash, created_at) VALUES (?, ?, ?, ?)",
            (chat_hash, hash_c, hash_a, "2026-03-05T12:00:00+08:00"),
        )
        conn.execute(
            """
            INSERT INTO assets (id, sha256, label, confidence, file_name, first_seen_at, first_seen_day, last_seen_at, seen_count, discoverer_hash, discoverer_name, description)
            VALUES (1, 'sha_nl_1', 'nailong', 0.99, 'nl_1.png', '2026-04-10T15:20:00+08:00', '2026-04-10', '2026-10-01T15:20:00+08:00', 12, ?, '奶霸王', '开心吃鸡腿的奶龙')
            """,
            (hash_a,),
        )
        conn.execute(
            """
            INSERT INTO assets (id, sha256, label, confidence, file_name, first_seen_at, first_seen_day, last_seen_at, seen_count, discoverer_hash, discoverer_name, description)
            VALUES (2, 'sha_nw_1', 'naiwa', 0.98, 'nw_1.png', '2026-05-12T22:10:00+08:00', '2026-05-12', '2026-09-01T22:10:00+08:00', 5, ?, '奶荷叶', '荷叶发呆奶蛙')
            """,
            (hash_b,),
        )
        # 观测记录
        obs_rows = [
            ("m1", 1, chat_hash, hash_a, "nailong", "nailong", 0.99, 1, "2026-04-10T15:20:00+08:00", "2026-04-10"),
            ("m2", 1, chat_hash, hash_a, "nailong", "nailong", 0.95, 1, "2026-04-10T15:25:00+08:00", "2026-04-10"),
            ("m3", 2, chat_hash, hash_a, "naiwa", "naiwa", 0.92, 1, "2026-05-12T22:10:00+08:00", "2026-05-12"),
            ("m4", 2, chat_hash, hash_b, "naiwa", "naiwa", 0.98, 1, "2026-05-12T22:15:00+08:00", "2026-05-12"),
        ]
        conn.executemany(
            """
            INSERT INTO observations
            (source_message_id, asset_id, chat_hash, sender_hash, predicted_label, final_label, confidence, accepted, observed_at, observed_day)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            obs_rows,
        )
        conn.execute(
            "INSERT INTO milk_daily_pairs (chat_hash, user_hash, pair_day, partner_hash, compatibility, rerolled) VALUES (?, ?, ?, ?, ?, ?)",
            (chat_hash, hash_a, "2026-06-01", hash_b, 96, 0),
        )
        conn.execute(
            "INSERT INTO milk_fortunes (chat_hash, sender_hash, fortune_day, payload_version, payload) VALUES (?, ?, ?, 1, ?)",
            (chat_hash, hash_a, "2026-06-01", json.dumps({"score": 98, "title": "奶龙赐福上上签"})),
        )
        conn.execute(
            "INSERT INTO guess_rounds (chat_hash, asset_id, answer, started_at, settled_at, winner_hash, winner_name) VALUES (?, 1, 'nailong', '2026-06-02T14:00:00+08:00', '2026-06-02T14:01:00+08:00', ?, '奶霸王')",
            (chat_hash, hash_a),
        )
    return store, chat_id, user_a


def test_annual_token_roundtrip_and_validation() -> None:
    token = encode_annual_token(
        year=2026,
        scope="personal",
        chat_hash="chat_h",
        user_hash="user_h",
        secret="test-secret",
        ttl_seconds=3600,
        now_ts=1_700_000_000,
    )
    decoded = decode_annual_token(token, secret="test-secret", now_ts=1_700_000_100)
    assert decoded is not None
    assert decoded.year == 2026
    assert decoded.scope == "personal"
    assert decoded.user_hash == "user_h"
    assert decoded.chat_hash == "chat_h"

    # 错误密钥 / 篡改 / 过期均拒绝
    assert decode_annual_token(token, secret="wrong-secret", now_ts=1_700_000_100) is None
    assert decode_annual_token(token + "x", secret="test-secret", now_ts=1_700_000_100) is None
    assert decode_annual_token(token, secret="test-secret", now_ts=1_700_010_000) is None


def test_parse_and_match_annual_feature() -> None:
    assert parse_annual_report_request("年度报告") is not None
    assert parse_annual_report_request("年度报告").scope == "personal"
    req_p = parse_annual_report_request("我的2026年度报告")
    assert req_p is not None and req_p.scope == "personal" and req_p.year == 2026
    req_g = parse_annual_report_request("2026群年度报告")
    assert req_g is not None and req_g.scope == "group" and req_g.year == 2026
    assert parse_annual_report_request("今天天气不错") is None

    async def dummy_handler(_ctx, _req):  # pragma: no cover
        raise AssertionError("not called")

    feature = AnnualReportFeature(dummy_handler)
    group_ctx_no_mention = MessageContext(
        platform="feishu",
        message_id="m1",
        chat_id="c1",
        chat_type="group",
        sender_id="u1",
        content_type="text",
        text="年度报告",
        mentioned_bot=False,
    )
    assert not feature.matches(group_ctx_no_mention)

    group_ctx_mention = MessageContext(
        platform="feishu",
        message_id="m2",
        chat_id="c1",
        chat_type="group",
        sender_id="u1",
        content_type="text",
        text="@我是奶龙 群年度报告",
        mentioned_bot=True,
        mentions=(MentionRef(user_id="bot", name="我是奶龙", is_bot=True),),
    )
    assert feature.matches(group_ctx_mention)


def test_annual_report_queries_posters_cards_and_web(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("NAILONG_ANNUAL_SECRET", "unit-test-secret")
    store, chat_id, user_a = _seed_annual_store(tmp_path)

    personal = store.personal_annual_report(year=2026, sender_id=user_a, chat_id=chat_id)
    assert personal.milk_name == "奶霸王"
    assert personal.total_observations == 3
    assert personal.nailong_count == 2
    assert personal.naiwa_count == 1
    assert personal.discovered_count == 1
    assert personal.invited_count == 1
    assert personal.guess_wins == 1
    assert personal.fortune_days == 1
    assert personal.best_partner is not None
    assert personal.best_partner.partner_name == "奶荷叶"

    group = store.group_annual_report(year=2026, chat_id=chat_id)
    assert group.total_observations == 4
    assert group.nailong_count == 2
    assert group.naiwa_count == 2
    assert len(group.top_senders) >= 2
    assert len(group.top_assets) >= 1

    # 渲染个人与群长图海报
    p_png = render_personal_annual_poster(personal, assets_dir=store.assets_dir)
    g_png = render_group_annual_poster(group, assets_dir=store.assets_dir)
    assert p_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert g_png.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(p_png)) as im:
        assert im.width == 900
        assert im.height >= 900

    # 飞书卡片与纯文本
    web_url = build_annual_web_url(
        year=2026,
        scope="personal",
        chat_hash=personal.chat_hash,
        user_hash=personal.user_hash,
    )
    p_card = build_personal_annual_card(personal, web_url=web_url)
    g_card = build_group_annual_card(group, web_url=web_url)
    assert p_card["schema"] == "2.0"
    assert g_card["schema"] == "2.0"
    assert "奶霸王" in format_personal_report_text(personal, web_url=web_url)
    assert "本群奶家年度报告" in format_group_report_text(group, web_url=web_url)

    # Web H5 页面与只读 API
    app = create_app(tmp_path)
    client = TestClient(app)
    assert client.get("/annual/2026").status_code == 200
    assert client.get("/static/annual.css").status_code == 200
    assert client.get("/static/annual.js").status_code == 200
    assert client.get("/api/annual/2026?t=bad-token").status_code == 403

    p_token = encode_annual_token(
        year=2026,
        scope="personal",
        chat_hash=personal.chat_hash,
        user_hash=personal.user_hash,
    )
    api_resp = client.get(f"/api/annual/2026?t={p_token}")
    assert api_resp.status_code == 200
    body = api_resp.json()
    assert body["scope"] == "personal"
    assert body["report"]["milk_name"] == "奶霸王"

    poster_resp = client.get(f"/api/annual/2026/poster.png?t={p_token}")
    assert poster_resp.status_code == 200
    assert poster_resp.headers["content-type"] == "image/png"
    assert poster_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    g_token = encode_annual_token(
        year=2026,
        scope="group",
        chat_hash=group.chat_hash,
    )
    g_api = client.get(f"/api/annual/2026?t={g_token}")
    assert g_api.status_code == 200
    assert g_api.json()["scope"] == "group"
    assert g_api.json()["report"]["total_observations"] == 4

    # TTS 语音彩蛋台词
    p_voice, p_line = build_personal_annual_speech_line(personal)
    assert p_voice == "nailong"
    assert "奶霸王" in p_line and len(p_line) <= 120
    g_voice, g_line = build_group_annual_speech_line(group)
    assert g_voice in {"nailong", "naiwa"}
    assert "2026" in g_line and len(g_line) <= 120


def test_should_broadcast_annual_report_schedule(monkeypatch) -> None:
    tz = ZoneInfo("Asia/Shanghai")
    monkeypatch.delenv("ANNUAL_REPORT_BROADCAST_DATE", raising=False)
    monkeypatch.delenv("ANNUAL_REPORT_BROADCAST_TIME", raising=False)

    assert not should_broadcast_annual_report(datetime(2026, 12, 29, 12, 0, tzinfo=tz))
    assert not should_broadcast_annual_report(datetime(2026, 12, 30, 10, 29, tzinfo=tz))
    assert should_broadcast_annual_report(datetime(2026, 12, 30, 10, 30, tzinfo=tz))
    assert should_broadcast_annual_report(datetime(2026, 12, 30, 23, 59, tzinfo=tz))
    assert not should_broadcast_annual_report(datetime(2026, 12, 31, 10, 30, tzinfo=tz))

    monkeypatch.setenv("ANNUAL_REPORT_BROADCAST_DATE", "12-11")
    monkeypatch.setenv("ANNUAL_REPORT_BROADCAST_TIME", "09:00")
    assert should_broadcast_annual_report(datetime(2026, 12, 11, 9, 0, tzinfo=tz))

