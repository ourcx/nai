"""把固定银月女声脚本包装成机器人可调用的 /tts 接口。"""

from __future__ import annotations

import hmac
import json
import os
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


HOST = os.getenv("TTS_HOST", "0.0.0.0")
PORT = int(os.getenv("TTS_PORT", "9882"))
TOKEN = os.environ["TTS_API_TOKEN"]
WORK_DIR = Path(
    os.getenv("NAINIANG_TTS_WORK_DIR", r"C:\Users\Administrator\dots-tts-lab")
)
OUTPUT_DIR = WORK_DIR / "narration-output"
SYNTHESIZE_CMD = WORK_DIR / "synthesize-default.cmd"
BUSY = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: dict[str, object]) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        if self.path != "/healthz":
            self._json(404, {"error": "not_found"})
            return
        self._json(
            200,
            {
                "status": "ok",
                "voice": "nainiang",
                "voice_id": "yinyue-reference-64s-v1",
                "busy": BUSY.locked(),
            },
        )

    def do_POST(self) -> None:
        if self.path != "/tts":
            self._json(404, {"error": "not_found"})
            return
        expected = f"Bearer {TOKEN}".encode()
        provided = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(provided, expected):
            self._json(401, {"error": "unauthorized"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= 4096:
            self._json(400, {"error": "invalid_request"})
            return
        try:
            payload = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError):
            self._json(400, {"error": "invalid_json"})
            return
        text = payload.get("text") if isinstance(payload, dict) else None
        voice = payload.get("voice", "nainiang") if isinstance(payload, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 200:
            self._json(400, {"error": "invalid_text"})
            return
        if voice != "nainiang":
            self._json(400, {"error": "voice_unavailable"})
            return
        if not BUSY.acquire(blocking=False):
            self._json(429, {"error": "busy"})
            return

        task_id = f"bot-nainiang-{uuid.uuid4().hex}"
        text_path = OUTPUT_DIR / f"{task_id}.txt"
        wav_path = OUTPUT_DIR / f"{task_id}.wav"
        try:
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            text_path.write_text(text.strip(), encoding="utf-8")
            subprocess.run(
                [
                    "cmd",
                    "/d",
                    "/c",
                    str(SYNTHESIZE_CMD),
                    "--text-file",
                    str(text_path),
                    "--output",
                    str(wav_path),
                ],
                cwd=WORK_DIR,
                check=True,
                timeout=300,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            content = wav_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except (OSError, subprocess.SubprocessError):
            self._json(503, {"error": "synthesis_failed"})
        finally:
            text_path.unlink(missing_ok=True)
            wav_path.unlink(missing_ok=True)
            BUSY.release()

    def log_message(self, _format: str, *_args: object) -> None:
        return


if __name__ == "__main__":
    if len(TOKEN) < 32:
        raise ValueError("TTS_API_TOKEN must contain at least 32 characters")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
