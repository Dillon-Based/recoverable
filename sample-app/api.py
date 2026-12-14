"""`api`: the estate's public edge. Serves /health for the ALB and Probes and
forwards the payment path to `payments-svc`."""

import os
import telemetry
from urllib.parse import urlsplit

from common import DownstreamError, HttpClient, JsonHandler, payment_id_from_path, serve


def make_handler(payments_url, client, ledger_url=None):
    payments_url = payments_url.rstrip("/")

    class Handler(JsonHandler):
        def do_GET(self):
            if self.path == "/health":
                self.send_health()
                return
            if urlsplit(self.path).path == "/balance":
                self._forward("GET", f"{(ledger_url or payments_url).rstrip('/')}{self.path}", peer="ledger-svc")
                return
            payment_id = payment_id_from_path(self.path)
            if payment_id is None:
                self.not_found()
                return
            self._forward("GET", f"{payments_url}/payments/{payment_id}")

        def do_POST(self):
            if self.path != "/payments":
                self.not_found()
                return
            body = self.read_json()
            if body is None:
                self.send_json(400, {"error": "body must be a JSON object"})
                return
            headers = {}
            key = self.headers.get("Idempotency-Key")
            if key is not None:
                headers["Idempotency-Key"] = key
            marker = self.headers.get("x-recoverable-synthetic")
            if marker is not None:
                headers["x-recoverable-synthetic"] = marker
            self._forward("POST", f"{payments_url}/payments", body, headers)

        def _forward(self, method, url, body=None, headers=None, peer="payments-svc"):
            try:
                status, payload = client.request(method, url, body, headers)
            except DownstreamError:
                self.send_json(502, {"error": f"{peer} unreachable"})
                return
            self.send_json(status, payload)

    return Handler


def main():
    telemetry.initialize("api")
    payments_url = os.environ["PAYMENTS_URL"]
    serve(make_handler(payments_url, HttpClient(timeout=15.0), os.environ["LEDGER_URL"]))


if __name__ == "__main__":
    main()
