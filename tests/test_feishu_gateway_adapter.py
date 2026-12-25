from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from nailong_classifier.adapters.base import IdentityScope
from nailong_classifier.adapters.config import AdapterConfig, create_adapter
from nailong_classifier.adapters.feishu import FeishuAdapter


def test_config_allows_keyless_gateway_without_app_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LARK_APP_ID", "cli_aa59b29d6a789bf1")
    monkeypatch.delenv("LARK_APP_SECRET", raising=False)
    monkeypatch.setenv("FEISHU_GATEWAY_URL", "http://127.0.0.1:19885")
    monkeypatch.setenv("FEISHU_GATEWAY_TOKEN", "gw-tok-nailong")

    cfg = AdapterConfig(
        instance_id="feishu-main",
        platform="feishu",
        settings={"app_id_env": "LARK_APP_ID", "app_secret_env": "LARK_APP_SECRET"},
        legacy=True,
    )
    adapter = create_adapter(cfg, isolate_feishu=False)
    assert isinstance(adapter, FeishuAdapter)
    assert adapter._gateway_url == "http://127.0.0.1:19885"
    assert adapter._gateway_token == "gw-tok-nailong"
    assert adapter.channel._config.domain == "http://127.0.0.1:19885"
    assert adapter.channel._config.transport.kind == "webhook"


def test_config_rejects_partial_gateway_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LARK_APP_ID", "cli_aa59b29d6a789bf1")
    monkeypatch.setenv("FEISHU_GATEWAY_URL", "http://127.0.0.1:19885")
    monkeypatch.delenv("FEISHU_GATEWAY_TOKEN", raising=False)

    cfg = AdapterConfig(
        instance_id="feishu-main",
        platform="feishu",
        settings={"app_id_env": "LARK_APP_ID", "app_secret_env": "LARK_APP_SECRET"},
        legacy=True,
    )
    with pytest.raises(ValueError, match="FEISHU_GATEWAY_URL"):
        create_adapter(cfg, isolate_feishu=False)


def test_gateway_stream_feeds_channel_handle_webhook_request() -> None:
    received: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_GET(self):  # noqa: N802
            assert self.headers.get("X-Gateway-Token") == "gw-tok-nailong"
            payload = "".join([
                json.dumps({"type": "hello", "latest_seq": 1}) + "\n",
                json.dumps({
                    "type": "event",
                    "seq": 1,
                    "event_type": "im.message.receive_v1",
                    "raw": {
                        "schema": "2.0",
                        "header": {"event_id": "ev_n1", "event_type": "im.message.receive_v1"},
                        "event": {"message": {"message_id": "om_n1"}},
                    },
                }) + "\n",
            ]).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    async def _run() -> None:
        scope = IdentityScope("feishu", "feishu-main", legacy=True)
        adapter = FeishuAdapter(
            scope,
            app_id="cli_aa59b29d6a789bf1",
            gateway_url=f"http://127.0.0.1:{port}",
            gateway_token="gw-tok-nailong",
        )
        done = asyncio.Event()

        async def _fake_connect() -> None:
            return None

        async def _fake_disconnect() -> None:
            return None

        async def _fake_handle_webhook(headers, body: bytes):
            received.append(body)
            done.set()
            return 200, b"{}"

        adapter.channel.connect = _fake_connect  # type: ignore[method-assign]
        adapter.channel.disconnect = _fake_disconnect  # type: ignore[method-assign]
        adapter.channel.handle_webhook_request = _fake_handle_webhook  # type: ignore[method-assign]

        await adapter.connect()
        try:
            await asyncio.wait_for(done.wait(), timeout=3.0)
            assert adapter._gateway_seq == 1
        finally:
            await adapter.close()

    try:
        asyncio.run(_run())
    finally:
        httpd.shutdown()
        httpd.server_close()

    assert len(received) == 1
    assert json.loads(received[0].decode("utf-8"))["header"]["event_id"] == "ev_n1"
