"""`payments-svc`: validates a payment, deduplicates it on its Idempotency-Key
in `redis`, checks the payer's daily limit and records it through `ledger-svc`.

The daily-limit check reads `postgres` directly, by a DSN fetched from SSM by
name at startup. That dependency is deliberate and undeclared: nothing in the
Terraform ties `payments-svc` to `postgres` (the planted hidden coupling).
"""

import contextlib
import json
import os
import sys
import threading
import time
from urllib.parse import urlencode

import telemetry
from common import DownstreamError, HttpClient, JsonHandler, payment_id_from_path, serve

DSN_PARAMETER = "/recoverable/postgres/database-url"
DAILY_LIMIT_CENTS = 10_000_000
PENDING = "pending"
PENDING_TTL_SECONDS = 300
RESPONSE_TTL_SECONDS = 86_400

DAILY_TOTAL = """
SELECT COALESCE(SUM(amount_cents), 0) FROM payments
WHERE from_account = %s AND created_at > now() - interval '24 hours'
"""


class CacheError(Exception):
    """`redis` could not be reached."""


class LimitError(Exception):
    """The direct `postgres` daily-limit read failed."""


def validate(key, body):
    """Return an error message, or None when the request is valid."""
    if not key:
        return "Idempotency-Key header is required"
    if not isinstance(body, dict):
        return "body must be a JSON object"
    for field in ("from_account", "to_account"):
        if not isinstance(body.get(field), str) or not body[field]:
            return f"{field} must be a non-empty string"
    amount = body.get("amount_cents")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        return "amount_cents must be a positive integer"
    return None


def make_handler(cache, ledger_url, client, daily_total, card_url=None, card_client=None):
    """cache: claim(key) -> bool, get(key) -> str | None, store(key, value), release(key);
    each raises CacheError when `redis` is down.
    daily_total(account) -> int, raising LimitError when `postgres` is down."""
    ledger_url = ledger_url.rstrip("/")
    card_client = card_client or client

    class Handler(JsonHandler):
        def do_GET(self):
            if self.path == "/health":
                self.send_health()
                return
            payment_id = payment_id_from_path(self.path)
            if payment_id is None:
                self.not_found()
                return
            try:
                status, payload = client.request("GET", f"{ledger_url}/payments/{payment_id}")
            except DownstreamError:
                self.send_json(503, {"error": "ledger-svc unreachable"})
                return
            self.send_json(status, payload)

        def do_POST(self):
            if self.path != "/payments":
                self.not_found()
                return
            key = self.headers.get("Idempotency-Key", "").strip()
            body = self.read_json()
            problem = validate(key, body)
            if problem:
                self.send_json(400, {"error": problem})
                return
            cache_key = f"idempotency:{key}"
            try:
                claimed = cache.claim(cache_key)
                if not claimed:
                    self._replay(cache.get(cache_key))
                    return
            except CacheError:
                self.send_json(503, {"error": "redis unavailable"})
                return
            marker = self.headers.get("x-recoverable-synthetic")
            accounts = [body[f].startswith("synthetic-") for f in ("from_account", "to_account")]
            synthetic = marker == "true" and all(accounts)
            if (marker is not None and not synthetic) or (any(accounts) and not synthetic):
                # A cached retry was replayed above; recover historical ledger rows after cache expiry.
                status, payload = (
                    self._legacy_replay(key, body) if marker is None else (400, {"error": "invalid synthetic payment"})
                )
            else:
                status, payload = self._record(key, body, synthetic)
            if status in (201, 202):
                # Recorded; ledger-svc is idempotent on the key, so a retry cannot double-post.
                with contextlib.suppress(CacheError):
                    cache.store(cache_key, json.dumps(payload))
            else:
                # The pending claim expires on its own.
                with contextlib.suppress(CacheError):
                    cache.release(cache_key)
            self.send_json(status, payload)

        def _replay(self, stored):
            if stored is None or stored == PENDING:
                self.send_json(409, {"error": "a request with this Idempotency-Key is in progress"})
            else:
                cached = json.loads(stored)
                try:
                    status, row = client.request("GET", f"{ledger_url}/payments/{cached['payment_id']}")
                except DownstreamError:
                    self.send_json(503, {"error": "ledger-svc unreachable"})
                    return
                if status != 200:
                    self.send_json(503, {"error": "ledger-svc unavailable"})
                    return
                self.send_json(202 if row.get("status") == "pending_authorization" else 201, row)

        def _legacy_replay(self, key, body):
            try:
                status, row = client.request("GET", f"{ledger_url}/payments-by-key?{urlencode({'key': key})}")
            except DownstreamError:
                return 503, {"error": "ledger-svc unreachable"}
            if status == 200 and all(row.get(f) == body[f] for f in ("from_account", "to_account", "amount_cents")):
                return (202 if row.get("status") == "pending_authorization" else 201), row
            if status >= 500:
                return 503, {"error": "ledger-svc unavailable"}
            return 400, {"error": "synthetic marker required"}

        def _record(self, key, body, synthetic=False):
            try:
                existing_status, existing = client.request(
                    "GET", f"{ledger_url}/payments-by-key?{urlencode({'key': key})}"
                )
            except DownstreamError:
                return 503, {"error": "ledger-svc unreachable"}
            if existing_status == 200:
                return (202 if existing.get("status") == "pending_authorization" else 201), existing
            if existing_status != 404:
                return (503 if existing_status >= 500 and existing_status != 501 else 502), {
                    "error": "ledger-svc unavailable"
                }
            try:
                spent = daily_total(body["from_account"])
            except LimitError:
                return 503, {"error": "postgres unavailable"}
            if spent + body["amount_cents"] > DAILY_LIMIT_CENTS:
                return 422, {"error": "daily limit exceeded"}
            payment = {
                "idempotency_key": key,
                "from_account": body["from_account"],
                "to_account": body["to_account"],
                "amount_cents": body["amount_cents"],
                "status": "settled" if card_available(card_url, card_client) else "pending_authorization",
            }
            try:
                route = "v2/synthetic-payments" if synthetic else "v2/payments"
                headers = {"x-recoverable-synthetic": "true"} if synthetic else None
                status, payload = client.request("POST", f"{ledger_url}/{route}", payment, headers)
            except DownstreamError:
                return 503, {"error": "ledger-svc unreachable"}
            if status == 201:
                return (202 if payload.get("status") == "pending_authorization" else 201), payload
            if status == 503:
                return 503, payload
            return 502, {"error": f"ledger-svc answered {status}"}

    return Handler


def card_available(card_url, client):
    if card_url is None:
        return True
    try:
        status, _ = client.request("GET", f"{card_url.rstrip('/')}/authorize")
        return status == 200
    except DownstreamError:
        return False


def retry_pending(ledger_url, card_url, ledger_client, card_client):
    if not card_available(card_url, card_client):
        return
    try:
        status, payload = ledger_client.request("GET", f"{ledger_url.rstrip('/')}/v2/pending-payments")
        if status == 200:
            for payment in payload.get("payments", []):
                if not card_available(card_url, card_client):
                    break
                ledger_client.request("POST", f"{ledger_url.rstrip('/')}/v2/settle/{payment['payment_id']}", {})
    except DownstreamError:
        pass


def start_worker(ledger_url, card_url, ledger_client, card_client, stop_event=None, interval=0.5):
    stop_event = stop_event or threading.Event()

    def run():
        while not stop_event.is_set():
            retry_pending(ledger_url, card_url, ledger_client, card_client)
            stop_event.wait(interval)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return stop_event, thread


class RedisCache:
    def __init__(self, client):
        self.client = client

    def _call(self, fn, *args, **kwargs):
        import redis

        try:
            with telemetry.dependency_span(
                "redis",
                self.client.connection_pool.connection_kwargs.get("host", "localhost"),
                self.client.connection_pool.connection_kwargs.get("port", 6379),
            ):
                return fn(*args, **kwargs)
        except redis.RedisError as error:
            raise CacheError(str(error)) from error

    def claim(self, key):
        return bool(self._call(self.client.set, key, PENDING, nx=True, ex=PENDING_TTL_SECONDS))

    def get(self, key):
        value = self._call(self.client.get, key)
        return None if value is None else value.decode()

    def store(self, key, value):
        self._call(self.client.set, key, value, ex=RESPONSE_TTL_SECONDS)

    def release(self, key):
        self._call(self.client.delete, key)


def postgres_daily_total(dsn):
    def daily_total(account):
        import psycopg

        try:
            from psycopg.conninfo import conninfo_to_dict

            peer = conninfo_to_dict(dsn)
            with (
                telemetry.dependency_span("postgresql", peer.get("host", "localhost"), peer.get("port", 5432)),
                psycopg.connect(dsn, connect_timeout=5) as conn,
            ):
                return int(conn.execute(DAILY_TOTAL, (account,)).fetchone()[0])
        except psycopg.Error as error:
            raise LimitError(str(error)) from error

    return daily_total


def fetch_dsn():
    """Read the DSN from SSM by name; retry until the parameter exists."""
    import boto3

    ssm = boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    while True:
        try:
            return ssm.get_parameter(Name=DSN_PARAMETER, WithDecryption=True)["Parameter"]["Value"]
        except Exception as error:  # noqa: BLE001 - keep retrying until the estate is up
            print(f"waiting for {DSN_PARAMETER}: {error}", file=sys.stderr, flush=True)
            time.sleep(5)


def main():
    telemetry.initialize("payments-svc")
    import redis

    client = redis.Redis(
        host=os.environ["REDIS_HOST"],
        port=int(os.environ.get("REDIS_PORT", "6379")),
        socket_timeout=2,
        socket_connect_timeout=2,
    )
    ledger_client = HttpClient(timeout=5.0)
    card_client = HttpClient(timeout=0.2)
    ledger_url, card_url = os.environ["LEDGER_URL"], os.environ["CARD_NETWORK_URL"]
    handler = make_handler(
        RedisCache(client),
        ledger_url,
        ledger_client,
        postgres_daily_total(fetch_dsn()),
        card_url,
        card_client,
    )
    start_worker(ledger_url, card_url, ledger_client, card_client)
    serve(handler)


if __name__ == "__main__":
    main()
