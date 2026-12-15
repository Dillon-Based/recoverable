"""Replay recorded GitHub exchanges from `tests/fixtures/github/`, in process or over a local server."""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/github"
COMMENTS = "/repos/octo/demo/issues/7/comments"
LABELS = "/repos/octo/demo/issues/7/labels"


def recorded(name: str, api: str) -> dict:
    """The exchange in `name.json`, its `{api}` placeholders filled in."""
    text = (FIXTURES / f"{name}.json").read_text(encoding="utf-8").replace("{api}", api)
    return json.loads(text)


class Replay:
    """Answers each (method, path) with the next of its recorded exchanges and keeps what was asked."""

    def __init__(self, api: str, routes: dict[tuple[str, str], list[str]]) -> None:
        self.api = api
        self.routes = {key: list(names) for key, names in routes.items()}
        self.requests: list[tuple[str, str, dict | None]] = []

    def answer(self, method: str, target: str, payload: dict | None, token: str | None) -> dict:
        self.requests.append((method, target, payload))
        self.tokens = [*getattr(self, "tokens", []), token]
        names = self.routes.get((method, target))
        if not names:
            return {"status": 404, "headers": {}, "body": {"message": f"unrecorded {method} {target}"}}
        return recorded(names.pop(0) if len(names) > 1 else names[0], self.api)

    def urlopen(self, request, timeout=None):
        """A stand-in for `urllib.request.urlopen`."""
        target = request.full_url.removeprefix(self.api)
        payload = json.loads(request.data) if request.data else None
        exchange = self.answer(request.get_method(), target, payload, request.get_header("Authorization"))
        if exchange["status"] >= 400:
            raise HTTPError(
                request.full_url, exchange["status"], "error", {}, io.BytesIO(json.dumps(exchange["body"]).encode())
            )
        return _Response(exchange)

    def serve(self) -> tuple[ThreadingHTTPServer, str]:
        """Start a local server for this replay; the caller shuts it down. Returns it and its root URL."""
        replay = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length)) if length else None
                exchange = replay.answer(self.command, self.path, payload, self.headers.get("Authorization"))
                data = json.dumps(exchange["body"]).encode()
                self.send_response(exchange["status"])
                for key, value in exchange["headers"].items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = _handle

            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        replay.api = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, replay.api


class _Response:
    def __init__(self, exchange: dict) -> None:
        self._body = json.dumps(exchange["body"]).encode()
        self.headers = exchange["headers"]

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None
