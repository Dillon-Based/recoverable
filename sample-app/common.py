"""Shared stdlib HTTP plumbing for the demo estate's services.

Each service builds a handler class from injected dependencies so tests can
run it in-process with fakes; real clients are created only in `main()`.
"""

import json
import os
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import telemetry

PORT = 8080


class DownstreamError(Exception):
    """A dependency could not be reached or did not answer in time."""


class HttpClient:
    """Minimal JSON-over-HTTP client. Raises DownstreamError when the peer is
    unreachable; any HTTP status (including 4xx/5xx) is returned to the caller."""

    def __init__(self, timeout=5.0):
        self.timeout = timeout

    def request(self, method, url, body=None, headers=None):
        with telemetry.client_span(method, url):
            propagated = dict(headers or {})
            telemetry.inject(propagated)
            return self._request(method, url, body, propagated)

    def _request(self, method, url, body=None, headers=None):  # noqa: RET503 - the second attempt returns or raises
        data = None if body is None else json.dumps(body).encode()
        request = Request(url, data=data, method=method, headers=dict(headers or {}))  # noqa: S310 - peer URLs come from the service's own environment
        if data is not None:
            request.add_header("Content-Type", "application/json")
        for attempt in range(2):
            try:
                with urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - peer URLs come from the service's own environment
                    return response.status, _decode(response.read())
            except HTTPError as error:
                try:
                    return error.code, _decode(error.read())
                except (IncompleteRead, OSError) as read_error:
                    if attempt == 1:
                        raise DownstreamError(f"{method} {url}: {read_error}") from read_error
            except (URLError, OSError, IncompleteRead) as error:
                if attempt == 1:
                    raise DownstreamError(f"{method} {url}: {error}") from error


def _decode(raw):
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {"error": "non-JSON response from downstream"}


class JsonHandler(BaseHTTPRequestHandler):
    """Base handler: JSON responses, JSON request bodies and a /health route.
    Answers HTTP/1.0 (one request per connection), so an unread request body
    can never be parsed as the next request."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for method in ("GET", "POST"):
            handler = cls.__dict__.get(f"do_{method}")
            if handler is not None:

                def wrapped(self, _handler=handler, _method=method):
                    with telemetry.server_span(_method, self.headers):
                        return _handler(self)

                setattr(cls, f"do_{method}", wrapped)

    def send_json(self, status, payload):
        body = (json.dumps(payload, separators=(",", ":")) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        """Return the decoded JSON body, or None when it is missing or invalid."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0:
            return None
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    def send_health(self):
        body = b'{"status":"ok"}\n'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def not_found(self):
        self.send_json(404, {"error": "not found"})

    def log_message(self, format, *args):
        if os.environ.get("QUIET_ACCESS_LOG") != "1":
            super().log_message(format, *args)


def payment_id_from_path(path):
    """`/payments/<id>` -> `<id>`; anything else -> None."""
    prefix = "/payments/"
    if not path.startswith(prefix):
        return None
    payment_id = path[len(prefix) :]
    return payment_id if payment_id and "/" not in payment_id else None


def make_server(handler_class, host="0.0.0.0", port=PORT):  # noqa: S104 - a container listens on every interface
    server = ThreadingHTTPServer((host, port), handler_class)
    server.daemon_threads = True
    return server


def serve(handler_class, port=PORT):
    make_server(handler_class, port=port).serve_forever()
