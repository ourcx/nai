from __future__ import annotations

import http.client
import json
import os
import ssl
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN_HOST = os.getenv("AILY_PROXY_HOST", "127.0.0.1")
LISTEN_PORT = int(os.getenv("AILY_PROXY_PORT", "9882"))
UPSTREAM_HOST = "lurlp.fn.bytedance.net"
UPSTREAM_PATH = "/api/aily-open-ai/chat/completions"
UPSTREAM_TIMEOUT = float(os.getenv("AILY_UPSTREAM_TIMEOUT", "45"))
MAX_BODY_BYTES = 32 * 1024 * 1024
RETRYABLE_STATUSES = frozenset({502, 503, 504})


class AilyProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "NailongAilyProxy"
    sys_version = ""

    def do_GET(self) -> None:
        if self.path != "/healthz":
            self.send_error(404)
            return
        body = json.dumps({"status": "ok", "upstream": UPSTREAM_HOST}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/chat/completions":
            self.send_error(404)
            return
        if self.headers.get("Transfer-Encoding"):
            self.send_error(400, "Content-Length Required")
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_error(411, "Length Required")
            return
        if not 0 < length <= MAX_BODY_BYTES:
            self.send_error(413, "Content Too Large")
            return
        self.connection.settimeout(UPSTREAM_TIMEOUT + 15)
        try:
            body = self.rfile.read(length)
        except TimeoutError:
            self.send_error(408, "Request Timeout")
            return
        if len(body) != length:
            self.send_error(400, "Incomplete Request")
            return

        started = time.monotonic()
        response = None
        payload = b""
        for attempt in range(2):
            connection = http.client.HTTPSConnection(
                UPSTREAM_HOST, timeout=UPSTREAM_TIMEOUT
            )
            try:
                connection.request(
                    "POST",
                    UPSTREAM_PATH,
                    body=body,
                    headers={
                        "Authorization": self.headers.get(
                            "Authorization", "Bearer aily"
                        ),
                        "Content-Type": "application/json",
                    },
                )
                response = connection.getresponse()
                payload = response.read()
                if response.status in RETRYABLE_STATUSES and attempt == 0:
                    time.sleep(0.3)
                    continue
                break
            except (ConnectionError, TimeoutError, ssl.SSLError, http.client.HTTPException):
                response = None
                if attempt == 0:
                    time.sleep(0.3)
                continue
            finally:
                connection.close()
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if response is None:
            print(f"aily upstream failed elapsed_ms={elapsed_ms}", flush=True)
            self.send_error(502, "Aily upstream unavailable")
            return
        print(
            f"aily status={response.status} req_bytes={length} "
            f"resp_bytes={len(payload)} elapsed_ms={elapsed_ms}",
            flush=True,
        )
        self.send_response(response.status, response.reason)
        self.send_header(
            "Content-Type",
            response.getheader("Content-Type", "application/json"),
        )
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, message_format: str, *args: object) -> None:
        print(f"{self.address_string()} - {message_format % args}", flush=True)


def main() -> None:
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), AilyProxyHandler)
    server.daemon_threads = True
    print(f"aily proxy listening on {LISTEN_HOST}:{LISTEN_PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
