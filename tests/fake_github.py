"""A pretend GitHub on this computer: the REST calls RepoBridge uses, and real Git over HTTP."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

TOKEN = "test-token-for-the-fake-server"


class FakeGitHub:
    def __init__(self, folder: Path):
        self.folder = folder
        self.repos: dict[str, dict] = {}
        self.requests: list[tuple[str, str]] = []
        self.force_visibility: bool | None = None
        self.refuse_push = False
        self.on_push = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):  # noqa: N802
                fake.handle(self, "GET")

            def do_PUT(self):  # noqa: N802
                fake.handle(self, "PUT")

            def do_POST(self):  # noqa: N802
                fake.handle(self, "POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def url(self, slug: str) -> str:
        return f"{self.base}/{slug}.git"

    def path(self, slug: str) -> Path:
        return self.folder / f"{slug}.git"

    def add(self, slug: str, private: bool = True, **extra) -> dict:
        path = self.path(slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(path)], check=True)
        subprocess.run(["git", "-C", str(path), "config", "http.receivepack", "true"], check=True)
        self.repos[slug.lower()] = {"full_name": slug, "private": private, "permissions": {"push": True},
                                    "archived": False, "default_branch": "main", "description": "", **extra}
        return self.repos[slug.lower()]

    def files(self, slug: str, ref: str = "main") -> set[str]:
        return set(self.git(slug, "ls-tree", "-r", "--name-only", ref).splitlines())

    def git(self, slug: str, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.path(slug)), *args], check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout.strip()

    # --- Requests ---

    def handle(self, request, method: str) -> None:
        path = urlsplit(request.path).path
        self.requests.append((method, path))
        body = request.rfile.read(int(request.headers.get("Content-Length") or 0))
        if ".git/" in path:
            return self.serve_git(request, method, body)
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.reply(request, 401, {"message": "Bad credentials"})
        status, data = self.answer(method, unquote(path), json.loads(body or b"null"))
        self.reply(request, status, data)

    def answer(self, method: str, path: str, body):
        parts = path.strip("/").split("/")
        if path == "/user":
            return 200, {"login": "me", "id": 42}
        if path == "/user/orgs":
            return 200, [{"login": "team"}]
        if path == "/user/repos" and method == "GET":
            return 200, list(self.repos.values())
        if method == "POST" and (path == "/user/repos" or parts[0] == "orgs"):
            slug = f"{'me' if path == '/user/repos' else parts[1]}/{body['name']}"
            if slug.lower() in self.repos:
                return 422, {"message": "Repository creation failed.",
                             "errors": [{"message": "name already exists on this account"}]}
            private = body["private"] if self.force_visibility is None else self.force_visibility
            return 201, self.add(slug, private, description=body["description"])
        repo = self.repos.get("/".join(parts[1:3]).lower())
        if parts[0] != "repos" or not repo:
            return 404, {"message": "Not Found"}
        if len(parts) == 3:
            return 200, repo
        if parts[3] == "topics":
            if method == "PUT":
                repo["topics"] = body["names"]
            return 200, {"names": repo.get("topics", [])}
        try:
            sha = self.git(repo["full_name"], "rev-parse", "--verify", "refs/heads/" + "/".join(parts[6:]))
            return 200, {"object": {"sha": sha}}
        except subprocess.CalledProcessError:
            return 409, {"message": "Git Repository is empty."}

    @staticmethod
    def reply(request, status: int, data) -> None:
        payload = json.dumps(data).encode()
        request.send_response(status)
        request.send_header("Content-Length", str(len(payload)))
        request.end_headers()
        request.wfile.write(payload)

    def serve_git(self, request, method: str, body: bytes) -> None:
        expected = "Basic " + base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        if request.headers.get("Authorization") != expected:
            request.send_response(401)
            request.send_header("WWW-Authenticate", 'Basic realm="fake"')
            request.send_header("Content-Length", "0")
            request.end_headers()
            return
        if self.refuse_push:
            return self.reply(request, 403, {})
        if method == "POST" and self.on_push:
            self.on_push()
        url = urlsplit(request.path)
        if request.headers.get("Content-Encoding") == "gzip":
            import gzip
            body = gzip.decompress(body)
        env = {**os.environ, "GIT_PROJECT_ROOT": str(self.folder), "GIT_HTTP_EXPORT_ALL": "1",
               "PATH_INFO": unquote(url.path), "QUERY_STRING": url.query, "REQUEST_METHOD": method,
               "CONTENT_TYPE": request.headers.get("Content-Type", ""), "REMOTE_USER": "me",
               "CONTENT_LENGTH": str(len(body)), "GIT_PROTOCOL": request.headers.get("Git-Protocol", "")}
        output = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True).stdout
        head, _, payload = output.partition(b"\r\n\r\n")
        headers = [line.split(": ", 1) for line in head.decode().split("\r\n") if line]
        status = next((int(v.split()[0]) for k, v in headers if k == "Status"), 200)
        request.send_response(status)
        for key, value in headers:
            if key != "Status":
                request.send_header(key, value)
        request.send_header("Content-Length", str(len(payload)))
        request.end_headers()
        request.wfile.write(payload)
