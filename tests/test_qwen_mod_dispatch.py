from __future__ import annotations

import asyncio
import importlib.util
import json
import threading
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from nailong_classifier.application.ai_mod_dispatcher import (
    AIModDispatcher,
    AIModDispatchResult,
    build_synthetic_context,
    resolve_dispatch_url,
)
from nailong_classifier.application.context import MentionRef, MessageContext, ResourceRef
from nailong_classifier.domain.milk_family import FAMILY_CHARACTERS
from nailong_classifier.integrations import mention_chat

QWEN_SERVICE_PATH = Path(__file__).resolve().parents[1] / "deploy" / "qwen" / "service.py"


class _FakeModRegistry:
    def __init__(self, entries: list[dict[str, Any]], *, active: bool = True) -> None:
        self._entries = entries
        self.active = active
        self.last_now: datetime | None = None

    def export_ai_catalog(self, now: datetime | None = None) -> list[dict[str, Any]]:
        self.last_now = now
        return list(self._entries) if self.active else []


def _sample_catalog() -> list[dict[str, Any]]:
    return [
        {
            "mod_id": "christmas",
            "name": "圣诞特别篇",
            "cues": ("圣诞", "圣诞派对", "圣诞树", "平安果", "christmas"),
            "description": "打开圣诞特别活动菜单，抽圣诞奶签与平安果彩蛋",
            "example": "圣诞派对",
        },
        {
            "mod_id": "milk_shop",
            "name": "奶龙商店",
            "cues": ("商店", "买道具", "鸡腿商店", "商城"),
            "description": "使用鸡腿兑换奶家族限定道具与装扮",
            "example": "奶龙商店",
        },
    ]


def _make_async_client_factory(handler):
    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, *, headers, json):
            return await handler(url, headers=headers, payload=json)

    return _FakeClient


# ---------------------------------------------------------------------------
# mention_chat.py dynamic catalog & stale copy tests
# ---------------------------------------------------------------------------


def test_mention_chat_dynamic_family_count_no_stale_108() -> None:
    expected = str(len(FAMILY_CHARACTERS))
    joined_descs = " ".join(desc for _, desc, _ in mention_chat.BOT_COMMAND_HINTS)
    joined_tips = " ".join(tip for _, _, tip in mention_chat.BOT_COMMAND_HINTS)
    assert expected in joined_descs
    assert expected in joined_tips
    assert "108位" not in joined_descs
    assert "108格" not in joined_descs
    assert "108 位" not in joined_tips


def test_match_command_hints_backwards_compat_and_dynamic_catalog() -> None:
    # Without mod_catalog: original built-in hints still match
    builtin = mention_chat.match_command_hints("我想抽个盲盒")
    assert builtin
    assert "奶家族盲盒" in builtin[0][0]

    # With mod_catalog: newly registered mod is discovered automatically
    catalog = _sample_catalog()
    matched = mention_chat.match_command_hints("今年有圣诞活动吗", mod_catalog=catalog)
    assert matched
    assert "圣诞派对" in matched[0][0]
    assert "圣诞派对" in matched[0][1]

    # Case-insensitive ASCII cue matching
    matched_ascii = mention_chat.match_command_hints("Happy CHRISTMAS!", mod_catalog=catalog)
    assert matched_ascii and "圣诞派对" in matched_ascii[0][0]

    # Duck-typed ModRegistry also works directly
    registry = _FakeModRegistry(catalog)
    matched_shop = mention_chat.match_command_hints("鸡腿商店怎么进", mod_catalog=registry)
    assert matched_shop and "奶龙商店" in matched_shop[0][0]


def test_choose_chat_reply_backwards_compat_and_catalog_boost(monkeypatch) -> None:
    # 0-arg call stays backwards compatible
    monkeypatch.setattr(mention_chat.secrets, "randbelow", lambda n: 0)
    assert mention_chat.choose_chat_reply() is False

    # With message matching a dynamic mod cue, always prefers chat/command hint
    assert mention_chat.choose_chat_reply("想看圣诞派对", mod_catalog=_sample_catalog()) is True
    assert mention_chat.choose_chat_reply("今天天气真好", mod_catalog=_sample_catalog()) is False


def test_select_mention_reply_forwards_dynamic_mod_to_qwen(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_post(self, url, *, headers, json):
        captured["url"] = url
        captured["json"] = json
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"text": "直接发「圣诞派对」就能参加今年的圣诞活动啦"},
        )

    monkeypatch.setenv("NAILONG_QWEN_URL", "http://127.0.0.1:19884/reply")
    monkeypatch.setenv("NAILONG_QWEN_TOKEN", "secret-token")
    monkeypatch.setattr(mention_chat.httpx.AsyncClient, "post", fake_post)

    reply = asyncio.run(
        mention_chat.select_mention_reply(
            "圣诞活动怎么玩",
            "",
            mod_catalog=_sample_catalog(),
        )
    )
    assert "commands" in captured["json"]
    assert any("圣诞派对" in cmd for cmd in captured["json"]["commands"])
    # Qwen reply mentioning the dynamic mod keyword is accepted
    assert "圣诞派对" in reply.text


# ---------------------------------------------------------------------------
# AIModDispatcher tests
# ---------------------------------------------------------------------------


def test_resolve_dispatch_url_variants() -> None:
    assert resolve_dispatch_url("http://127.0.0.1:19884/reply") == "http://127.0.0.1:19884/dispatch"
    assert resolve_dispatch_url("http://127.0.0.1:19884/dispatch") == "http://127.0.0.1:19884/dispatch"
    assert resolve_dispatch_url("http://127.0.0.1:19884") == "http://127.0.0.1:19884/dispatch"
    assert resolve_dispatch_url("http://127.0.0.1:19884/") == "http://127.0.0.1:19884/dispatch"
    assert resolve_dispatch_url("") == ""


def test_dispatcher_prefilter_skips_qwen_on_pure_banter() -> None:
    called = False

    async def should_not_call(url, *, headers, payload):
        nonlocal called
        called = True
        raise AssertionError("Qwen should not be called for pure banter")

    dispatcher = AIModDispatcher(
        qwen_url="http://127.0.0.1:19884/reply",
        qwen_token="tok",
        catalog_source=_sample_catalog(),
        client_factory=_make_async_client_factory(should_not_call),
    )
    result = asyncio.run(dispatcher.decide("今天午饭吃啥好呢"))
    assert not called
    assert result == AIModDispatchResult(
        action="chat",
        mod_id=None,
        command=None,
        reason="no_cue_match",
    )


def test_dispatcher_qwen_invoke_and_chat() -> None:
    seen_requests: list[dict[str, Any]] = []

    async def fake_post(url, *, headers, payload):
        seen_requests.append({"url": url, "headers": headers, "payload": payload})
        if "圣诞" in payload["message"]:
            body = {"action": "invoke", "mod_id": "christmas", "command": "圣诞派对"}
        else:
            body = {"action": "chat"}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)

    registry = _FakeModRegistry(_sample_catalog())
    dispatcher = AIModDispatcher(
        qwen_url="http://127.0.0.1:19884/reply",
        qwen_token="my-token",
        catalog_source=registry,
        client_factory=_make_async_client_factory(fake_post),
    )

    now = datetime(2026, 12, 24, 18, 0, 0)
    res_invoke = asyncio.run(dispatcher.decide("我想参加圣诞活动", now=now))
    assert registry.last_now == now
    assert res_invoke == AIModDispatchResult(
        action="invoke",
        mod_id="christmas",
        command="圣诞派对",
        reason="qwen_invoke",
    )
    assert seen_requests[0]["url"] == "http://127.0.0.1:19884/dispatch"
    assert seen_requests[0]["headers"]["Authorization"] == "Bearer my-token"
    assert seen_requests[0]["payload"]["tools"][0]["mod_id"] == "christmas"

    res_chat = asyncio.run(dispatcher.decide("商店关门了吗"))
    assert res_chat.action == "chat"
    assert res_chat.reason == "qwen_chat"

    # When registry deactivates the seasonal mod, it is no longer dispatched
    registry.active = False
    res_inactive = asyncio.run(dispatcher.decide("我想参加圣诞活动"))
    assert res_inactive.action == "chat"
    assert res_inactive.reason == "empty_catalog"


@pytest.mark.parametrize(
    "bad_body,expected_reason",
    [
        (
            {"action": "invoke", "mod_id": "evil_unregistered", "command": "rm -rf"},
            "rejected_unknown_mod",
        ),
        (
            {"action": "invoke", "mod_id": "christmas", "command": "   "},
            "rejected_empty_command",
        ),
        (
            {"action": "invoke", "mod_id": "christmas", "command": "圣诞派对\n注入"},
            "rejected_empty_command",
        ),
        (
            {"action": "explode", "mod_id": "christmas", "command": "圣诞派对"},
            "invalid_qwen_action",
        ),
        ("not-a-dict", "invalid_qwen_response"),
    ],
)
def test_dispatcher_rejects_unwhitelisted_or_malformed_qwen_output(
    bad_body: Any,
    expected_reason: str,
) -> None:
    async def fake_post(url, *, headers, payload):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: bad_body)

    dispatcher = AIModDispatcher(
        qwen_url="http://127.0.0.1:19884/reply",
        qwen_token="tok",
        catalog_source=_sample_catalog(),
        client_factory=_make_async_client_factory(fake_post),
    )
    result = asyncio.run(dispatcher.decide("帮我打开圣诞派对"))
    assert result.action == "chat"
    assert result.mod_id is None
    assert result.command is None
    assert result.reason == expected_reason


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("connection refused"),
        httpx.HTTPStatusError(
            "busy",
            request=httpx.Request("POST", "http://127.0.0.1:19884/dispatch"),
            response=httpx.Response(503),
        ),
    ],
)
def test_dispatcher_timeout_and_503_local_fallback(exc: Exception) -> None:
    async def failing_post(url, *, headers, payload):
        raise exc

    dispatcher = AIModDispatcher(
        qwen_url="http://127.0.0.1:19884/reply",
        qwen_token="tok",
        catalog_source=_sample_catalog(),
        client_factory=_make_async_client_factory(failing_post),
    )
    # Clear intent triggers deterministic local fallback
    res = asyncio.run(dispatcher.decide("我想玩圣诞活动"))
    assert res.action == "invoke"
    assert res.mod_id == "christmas"
    assert res.command == "圣诞派对"
    assert res.reason == "local_fallback_intent"

    # Negated phrasing stays in chat
    res_neg = asyncio.run(dispatcher.decide("我不想玩圣诞派对"))
    assert res_neg.action == "chat"
    assert res_neg.reason == "fallback_negated"

    # Pure banter mentioning a cue without intent stays in chat
    res_banter = asyncio.run(dispatcher.decide("圣诞节快到了真冷"))
    assert res_banter.action == "chat"
    assert res_banter.reason == "fallback_chat"

    # With fallback disabled, returns qwen_unavailable
    strict_dispatcher = AIModDispatcher(
        qwen_url="http://127.0.0.1:19884/reply",
        qwen_token="tok",
        catalog_source=_sample_catalog(),
        enable_local_fallback=False,
        client_factory=_make_async_client_factory(failing_post),
    )
    res_strict = asyncio.run(strict_dispatcher.decide("我想玩圣诞活动"))
    assert res_strict.action == "chat"
    assert res_strict.reason == "qwen_unavailable"


def test_build_synthetic_context_preserves_fields_and_marks_metadata() -> None:
    orig = MessageContext(
        platform="feishu",
        message_id="om_123",
        chat_id="oc_456",
        sender_id="ou_789",
        text="帮我打开圣诞活动",
        chat_type="group",
        sender_name="小明",
        mentioned_bot=True,
        resources=(ResourceRef(type="image", key="img_1"),),
        mentions=(MentionRef(user_id="ou_target", name="小红", is_bot=False),),
        metadata={"existing": 1},
    )
    synthetic = build_synthetic_context(orig, "  圣诞派对  ", mod_id="christmas")
    assert synthetic.text == "圣诞派对"
    assert synthetic.platform == orig.platform
    assert synthetic.message_id == orig.message_id
    assert synthetic.chat_id == orig.chat_id
    assert synthetic.sender_id == orig.sender_id
    assert synthetic.mentions == orig.mentions
    assert synthetic.resources == orig.resources
    assert synthetic.metadata["existing"] == 1
    assert synthetic.metadata["ai_dispatched"] is True
    assert synthetic.metadata["ai_original_text"] == "帮我打开圣诞活动"
    assert synthetic.metadata["ai_dispatched_mod_id"] == "christmas"
    # Original metadata dict must not be mutated
    assert "ai_dispatched" not in orig.metadata

    with pytest.raises(ValueError):
        build_synthetic_context(orig, "   ")


# ---------------------------------------------------------------------------
# deploy/qwen/service.py /dispatch & /reply HTTP tests
# ---------------------------------------------------------------------------


def _load_qwen_service_module():
    spec = importlib.util.spec_from_file_location("qwen_service_under_test", QWEN_SERVICE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_qwen_service_dispatch_helpers() -> None:
    svc = _load_qwen_service_module()
    tools = [
        {"mod_id": "christmas", "description": "圣诞活动", "example": "圣诞派对"},
        {"mod_id": "milk_shop", "description": "鸡腿商店", "example": "奶龙商店"},
    ]
    msgs = svc.build_dispatch_messages("我想玩圣诞活动", tools)
    assert len(msgs) == 2
    assert "0. 仅闲聊" in msgs[1]["content"]
    assert "1. 圣诞活动（指令：圣诞派对）" in msgs[1]["content"]

    assert svc.select_dispatch_result(tools, [0.1, 0.8, 0.1]) == {
        "action": "invoke",
        "mod_id": "christmas",
        "command": "圣诞派对",
    }
    assert svc.select_dispatch_result(tools, [0.6, 0.3, 0.1]) == {"action": "chat"}
    assert svc.select_dispatch_result(tools, [0.35, 0.36, 0.29], min_prob=0.45) == {
        "action": "chat"
    }
    assert svc.validate_dispatch_payload({"message": "", "tools": tools}) is None
    assert svc.validate_dispatch_payload({"message": "hi", "tools": "bad"}) is None


def test_qwen_service_http_dispatch_and_reply(monkeypatch) -> None:
    svc = _load_qwen_service_module()
    monkeypatch.setattr(svc, "TOKEN", "unit-test-token")
    monkeypatch.setattr(
        svc,
        "generate",
        lambda message, lines, verbatim=False, commands=None: f"reply:{message}",
    )
    monkeypatch.setattr(
        svc,
        "dispatch",
        lambda message, tools: {
            "action": "invoke",
            "mod_id": tools[0]["mod_id"],
            "command": tools[0]["example"],
        },
    )

    server = ThreadingHTTPServer(("127.0.0.1", 0), svc.Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        auth = {"Authorization": "Bearer unit-test-token"}

        with httpx.Client(timeout=5, trust_env=False) as client:
            # 1) Unauthorized
            r_unauth = client.post(
                f"{base}/dispatch",
                headers={"Authorization": "Bearer wrong"},
                json={"message": "圣诞", "tools": []},
            )
            assert r_unauth.status_code == 401

            # 2) Valid /dispatch
            r_ok = client.post(
                f"{base}/dispatch",
                headers=auth,
                json={
                    "message": "我想玩圣诞活动",
                    "tools": [
                        {"mod_id": "christmas", "description": "圣诞活动", "example": "圣诞派对"}
                    ],
                },
            )
            assert r_ok.status_code == 200
            assert r_ok.json() == {
                "action": "invoke",
                "mod_id": "christmas",
                "command": "圣诞派对",
            }

            # 3) Empty tools returns chat without invoking model
            r_empty = client.post(
                f"{base}/dispatch",
                headers=auth,
                json={"message": "你好", "tools": []},
            )
            assert r_empty.status_code == 200
            assert r_empty.json() == {"action": "chat"}

            # 4) Invalid payload returns 400
            r_bad = client.post(
                f"{base}/dispatch",
                headers=auth,
                json={
                    "message": "你好",
                    "tools": [{"mod_id": "", "description": "x", "example": "y"}],
                },
            )
            assert r_bad.status_code == 400

            # 5) Backwards-compatible /reply
            r_reply = client.post(
                f"{base}/reply",
                headers=auth,
                json={"message": "你好", "lines": ["奶龙来啦"]},
            )
            assert r_reply.status_code == 200
            assert r_reply.json() == {"text": "reply:你好"}

            # 6) Busy slot returns 503 for both /dispatch and /reply
            assert svc.slot.acquire(blocking=False)
            try:
                r_busy = client.post(
                    f"{base}/dispatch",
                    headers=auth,
                    json={
                        "message": "圣诞",
                        "tools": [
                            {
                                "mod_id": "christmas",
                                "description": "圣诞活动",
                                "example": "圣诞派对",
                            }
                        ],
                    },
                )
                assert r_busy.status_code == 503
            finally:
                svc.slot.release()

            # 7) Unknown route returns 404
            r_404 = client.post(f"{base}/unknown", headers=auth, content=json.dumps({}))
            assert r_404.status_code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_live_mod_registry_integration() -> None:
    """直接集成真实 ModRegistry（ChristmasMod），验证零硬编码发现与调度。"""
    from nailong_classifier.application.mods import build_default_mod_registry

    registry = build_default_mod_registry()
    active_now = datetime(2026, 12, 24, 12, 0, 0)
    catalog = registry.export_ai_catalog(now=active_now)
    assert any(item["mod_id"] == "christmas_event" for item in catalog)

    hints = mention_chat.match_command_hints("今年有圣诞活动吗", mod_catalog=catalog)
    assert hints and "圣诞" in hints[0][0]

    dispatcher = AIModDispatcher(
        qwen_url="",
        qwen_token="",
        catalog_source=registry,
    )
    res = asyncio.run(dispatcher.decide("我想参加圣诞活动", now=active_now))
    assert res.action == "invoke"
    assert res.mod_id == "christmas_event"
    assert res.command

