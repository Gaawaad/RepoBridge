"""A pretend AI service on this computer: the OpenAI-style calls and Ollama's own."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "test-key-for-the-fake-service"


class FakeAI:
    def __init__(self):
        self.requests: list[tuple[str, dict | None]] = []
        self.answer = "An answer"
        self.models = ["openai/gpt-oss-120b", "whisper-large-v3", "models/other-chat", "text-embedding-1"]
        self.failure: tuple[int, object] | None = None
        self.redirect = ""
        self.finish = "stop"
        self.delay = 0.0
        self.raw: bytes | None = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):  # noqa: N802
                fake.handle(self, None)

            def do_POST(self):  # noqa: N802
                fake.handle(self, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def sent(self) -> str:
        """Everything that reached the service."""
        return json.dumps([body for _, body in self.requests if body], ensure_ascii=False)

    def handle(self, request, body) -> None:
        self.requests.append((request.path, body))
        time.sleep(self.delay)
        if self.redirect:
            request.send_response(307)
            request.send_header("Location", self.redirect)
            request.send_header("Content-Length", "0")
            request.end_headers()
            return
        status, data = self.failure or self.reply(request, body)
        payload = self.raw if self.raw is not None else json.dumps(data).encode()
        try:
            request.send_response(status)
            request.send_header("Content-Length", str(len(payload)))
            request.end_headers()
            request.wfile.write(payload)
        except OSError:
            pass  # The app gave up waiting

    def reply(self, request, body):
        message = {"role": "assistant", "content": self.answer}
        if request.path == "/api/tags":
            return 200, {"models": [{"name": name} for name in self.models]}
        if request.path == "/api/chat":
            return 200, {"message": message, "done_reason": self.finish}
        if request.headers.get("Authorization") != f"Bearer {KEY}":
            return 401, {"error": {"message": f"Bad key {request.headers.get('Authorization', '')[7:]}"}}
        if request.path == "/models":
            return 200, {"data": [{"id": name} for name in self.models]}
        return 200, {"choices": [{"message": message, "finish_reason": self.finish}]}
