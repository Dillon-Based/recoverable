"""The payment path api -> payments-svc -> ledger-svc, run in-process over real
HTTP with fakes for redis and postgres (I/O & edge-case matrix of story 2)."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tests.builders import payment_request
from tests.conftest import FIXED_AS_OF
from tests.support.sample_app import REPO_ROOT, load, running

common = load("common")
api = load("api")
payments_svc = load("payments_svc")
ledger_svc = load("ledger_svc")

UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"
VALID = payment_request()


class FakeCache:
    """Dict-backed stand-in for RedisCache; `down` makes every call fail."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.down = False

    def _check(self) -> None:
        if self.down:
            raise payments_svc.CacheError("connection refused")

    def claim(self, key: str) -> bool:
        self._check()
        if key in self.values:
            return False
        self.values[key] = payments_svc.PENDING
        return True

    def get(self, key: str) -> str | None:
        self._check()
        return self.values.get(key)

    def store(self, key: str, value: str) -> None:
        self._check()
        self.values[key] = value

    def release(self, key: str) -> None:
        self._check()
        self.values.pop(key, None)


class FakeStore:
    """In-memory stand-in for ledger-svc's PostgresStore, idempotent on the key."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.down = False
        self.next_id = 1

    def _check(self) -> None:
        if self.down:
            raise ledger_svc.StoreError("could not connect")

    def insert(self, payment: dict) -> dict:
        self._check()
        for row in self.rows.values():
            if row["idempotency_key"] == payment["idempotency_key"]:
                return row
        row = {
            **payment,
            "payment_id": f"00000000-0000-4000-8000-{self.next_id:012d}",
            "created_at": FIXED_AS_OF.isoformat(),
        }
        self.next_id += 1
        self.rows[row["payment_id"]] = row
        return row

    def get(self, payment_id: str) -> dict | None:
        self._check()
        return self.rows.get(payment_id)

    def get_by_key(self, key):
        self._check()
        return next((r for r in self.rows.values() if r["idempotency_key"] == key), None)

    def pending(self):
        self._check()
        return [row.copy() for row in self.rows.values() if row.get("status") == "pending_authorization"]

    def settle(self, payment_id):
        self._check()
        row = self.rows.get(payment_id)
        if row and row.get("status") == "pending_authorization":
            row["status"] = "settled"
        return row

    def balance(self, account):
        self._check()
        return sum(
            (int(r["to_account"] == account) - int(r["from_account"] == account)) * r["amount_cents"]
            for r in self.rows.values()
            if r.get("status", "settled") == "settled"
            and (account.startswith("synthetic-") or not r.get("synthetic", False))
        )

    def daily_total(self, account: str) -> int:
        """The hidden direct read payments-svc makes against the same table."""
        if self.down:
            raise payments_svc.LimitError("could not connect")
        return sum(r["amount_cents"] for r in self.rows.values() if r["from_account"] == account)


@dataclass
class Estate:
    url: str
    cache: FakeCache = field(default_factory=FakeCache)
    store: FakeStore = field(default_factory=FakeStore)


def call(
    url: str,
    method: str = "GET",
    body: object = None,
    key: str | None = None,
    raw: bytes | None = None,
    synthetic: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    request = Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if key is not None:
        request.add_header("Idempotency-Key", key)
    if synthetic is not None:
        request.add_header("x-recoverable-synthetic", synthetic)
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def pay(estate: Estate, body: object = VALID, key: str | None = "key-1", **kwargs) -> tuple[int, dict]:
    return call(estate.url + "/payments", "POST", body, key, **kwargs)


@pytest.fixture
def estate():
    """api -> payments-svc -> ledger-svc wired over localhost HTTP."""
    cache, store = FakeCache(), FakeStore()
    with ExitStack() as stack:
        ledger_url = stack.enter_context(running(ledger_svc.make_handler(store)))
        payments_url = stack.enter_context(
            running(payments_svc.make_handler(cache, ledger_url, common.HttpClient(timeout=5), store.daily_total))
        )
        api_url = stack.enter_context(running(api.make_handler(payments_url, common.HttpClient(timeout=5), ledger_url)))
        yield Estate(api_url, cache, store)


# --- New payment / repeat key / lookup --------------------------------------


@pytest.mark.p1
@pytest.mark.covers("1.2:AC-1")
def test_new_payment_returns_201_with_id_and_records_one_row(estate):
    status, body = pay(estate)

    assert status == 201
    assert body["payment_id"] in estate.store.rows
    assert len(estate.store.rows) == 1
    assert body["amount_cents"] == 1250


@pytest.mark.p1
@pytest.mark.covers("1.14:AC-2")
def test_repeat_key_returns_same_body_without_second_row(estate):
    first = pay(estate)
    second = pay(estate)

    assert second == first
    assert len(estate.store.rows) == 1


@pytest.mark.p1
def test_distinct_keys_record_distinct_rows(estate):
    pay(estate, key="key-1")
    pay(estate, key="key-2")

    assert len(estate.store.rows) == 2


@pytest.mark.p1
@pytest.mark.covers("1.2:AC-1")
def test_lookup_reads_the_row_back_from_ledger(estate):
    _, created = pay(estate)

    status, body = call(f"{estate.url}/payments/{created['payment_id']}")

    assert status == 200
    assert body == estate.store.rows[created["payment_id"]]


@pytest.mark.p1
@pytest.mark.parametrize("payment_id", [UNKNOWN_ID, "not-a-uuid"])
def test_lookup_of_unknown_id_is_404(estate, payment_id):
    status, _ = call(f"{estate.url}/payments/{payment_id}")

    assert status == 404


# --- Invalid body ------------------------------------------------------------


@pytest.mark.p1
@pytest.mark.parametrize(
    ("body", "key"),
    [
        ({k: v for k, v in VALID.items() if k != "from_account"}, "k"),
        ({k: v for k, v in VALID.items() if k != "to_account"}, "k"),
        ({k: v for k, v in VALID.items() if k != "amount_cents"}, "k"),
        ({**VALID, "amount_cents": 0}, "k"),
        ({**VALID, "amount_cents": -5}, "k"),
        ({**VALID, "amount_cents": 12.5}, "k"),
        ({**VALID, "amount_cents": "1250"}, "k"),
        ({**VALID, "amount_cents": True}, "k"),
        ({**VALID, "from_account": ""}, "k"),
        (["not", "an", "object"], "k"),
        (VALID, None),
        (VALID, ""),
    ],
    ids=[
        "no-from",
        "no-to",
        "no-amount",
        "zero",
        "negative",
        "float",
        "string",
        "bool",
        "empty-from",
        "array",
        "no-key",
        "empty-key",
    ],
)
def test_invalid_request_is_400_and_records_nothing(estate, body, key):
    status, _ = pay(estate, body, key)

    assert status == 400
    assert estate.store.rows == {}
    assert estate.cache.values == {}


@pytest.mark.p1
def test_malformed_json_is_400(estate):
    status, _ = pay(estate, raw=b"{not json")

    assert status == 400
    assert estate.store.rows == {}


# --- Dependencies down ---------------------------------------------------------


@pytest.mark.p1
def test_redis_down_is_503_and_records_nothing(estate):
    estate.cache.down = True

    status, _ = pay(estate)

    assert status == 503
    assert estate.store.rows == {}


@pytest.mark.p1
def test_postgres_down_is_503_and_releases_the_key(estate):
    estate.store.down = True
    status, _ = pay(estate)
    assert status == 503
    assert estate.cache.values == {}

    estate.store.down = False
    status, _ = pay(estate)
    assert status == 201


@pytest.mark.p1
def test_postgres_down_on_lookup_is_503(estate):
    estate.store.down = True

    status, _ = call(f"{estate.url}/payments/{UNKNOWN_ID}")

    assert status == 503


@pytest.mark.p1
@pytest.mark.parametrize("method", ["POST", "GET"])
def test_ledger_unreachable_is_503_with_no_silent_success(method, closed_port_url):
    cache, store = FakeCache(), FakeStore()
    payments = payments_svc.make_handler(cache, closed_port_url(), common.HttpClient(timeout=2), store.daily_total)
    with (
        running(payments) as payments_url,
        running(api.make_handler(payments_url, common.HttpClient(timeout=5))) as api_url,
    ):
        if method == "POST":
            status, _ = pay(Estate(api_url))
        else:
            status, _ = call(f"{api_url}/payments/{UNKNOWN_ID}")

    assert status == 503
    assert cache.values == {}


@pytest.mark.p1
@pytest.mark.parametrize("method", ["POST", "GET"])
def test_payments_svc_unreachable_is_502(method, closed_port_url):
    with running(api.make_handler(closed_port_url(), common.HttpClient(timeout=2))) as api_url:
        if method == "POST":
            status, _ = pay(Estate(api_url))
        else:
            status, _ = call(f"{api_url}/payments/{UNKNOWN_ID}")

    assert status == 502


@pytest.mark.p1
def test_pending_key_is_409_not_a_second_payment(estate):
    estate.cache.values["idempotency:key-1"] = payments_svc.PENDING

    status, _ = pay(estate)

    assert status == 409
    assert estate.store.rows == {}


# --- Hidden coupling: the daily-limit read --------------------------------------


@pytest.mark.p1
def test_daily_limit_read_from_postgres_rejects_with_422(estate):
    status, _ = pay(estate, {**VALID, "amount_cents": payments_svc.DAILY_LIMIT_CENTS}, key="big")
    assert status == 201

    status, _ = pay(estate, {**VALID, "amount_cents": 1}, key="over")

    assert status == 422
    assert len(estate.store.rows) == 1
    assert "idempotency:over" not in estate.cache.values


# --- Live: the deployed estate --------------------------------------------------


def _deployed_api_url() -> str:
    url = os.environ.get("RECOVERABLE_API_URL")
    if url:
        return url.rstrip("/")
    return subprocess.run(
        ["terraform", f"-chdir={REPO_ROOT / 'infra' / 'estate'}", "output", "-raw", "api_url"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.covers("1.2:AC-1")
def test_live_payment_through_alb_is_read_back_from_postgres():
    url = _deployed_api_url()
    key = f"live-{uuid.uuid4()}"
    body = payment_request("live-probe-a", "live-probe-b", 1)

    status, created = call(url + "/payments", "POST", body, key)
    assert status == 201, created
    assert call(url + "/payments", "POST", body, key) == (201, created)

    status, row = call(f"{url}/payments/{created['payment_id']}")

    assert status == 200
    assert row["payment_id"] == created["payment_id"]
    assert row["idempotency_key"] == key
    assert row["amount_cents"] == 1


@pytest.mark.p1
@pytest.mark.parametrize("failure", ["transport", "incomplete"])
@pytest.mark.covers("1.14:AC-2", "1.14:AC-3")
def test_http_client_retries_once_with_same_request(monkeypatch, failure):
    from http.client import IncompleteRead
    from urllib.error import URLError

    attempts = []

    class Response:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self):
            if failure == "incomplete" and len(attempts) == 1:
                raise IncompleteRead(b'{"ok"', 5)
            return b'{"ok": true}'

    def open_request(request, timeout):
        attempts.append((request.data, dict(request.header_items())))
        if failure == "transport" and len(attempts) == 1:
            raise URLError("temporary")
        return Response()

    monkeypatch.setattr(common, "urlopen", open_request)
    assert common.HttpClient().request("POST", "http://peer/payments", VALID, {"Idempotency-Key": "same"}) == (
        201,
        {"ok": True},
    )
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]


@pytest.mark.p1
@pytest.mark.parametrize("failure", ["transport", "incomplete"])
@pytest.mark.covers("1.14:AC-2")
def test_http_client_bounds_transport_failures(monkeypatch, failure):
    from http.client import IncompleteRead
    from urllib.error import URLError

    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        if failure == "incomplete":
            raise IncompleteRead(b"part", 5)
        raise URLError("down")

    monkeypatch.setattr(common, "urlopen", fail)
    with pytest.raises(common.DownstreamError):
        common.HttpClient().request("GET", "http://peer")
    assert len(calls) == 2


@pytest.mark.p1
@pytest.mark.covers("1.14:AC-2")
def test_http_client_returns_http_status_without_retry(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    calls = []

    def respond(*args, **kwargs):
        calls.append(1)
        raise HTTPError("http://peer", 503, "unavailable", {}, BytesIO(b'{"error":"down"}'))

    monkeypatch.setattr(common, "urlopen", respond)
    assert common.HttpClient().request("GET", "http://peer") == (503, {"error": "down"})
    assert len(calls) == 1


@pytest.mark.p1
@pytest.mark.covers("1.14:AC-2")
def test_ambiguous_payment_retry_while_first_request_is_in_flight():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    cache, store = FakeCache(), FakeStore()
    started, finish = Event(), Event()

    def slow_total(account):
        started.set()
        assert finish.wait(5)
        return store.daily_total(account)

    with running(ledger_svc.make_handler(store)) as ledger_url:
        handler = payments_svc.make_handler(cache, ledger_url, common.HttpClient(), slow_total)
        with running(handler) as url, ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(call, url + "/payments", "POST", VALID, "race")
            assert started.wait(5)
            assert call(url + "/payments", "POST", VALID, "race")[0] == 409
            finish.set()
            assert first.result(timeout=5)[0] == 201
            assert call(url + "/payments", "POST", VALID, "race")[0] == 201
            assert len(store.rows) == 1


@pytest.mark.p1
def test_http_client_retries_failed_http_error_body_read(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    calls = []

    class BrokenBody(BytesIO):
        def read(self, *args):
            raise OSError("connection lost while reading")

    def respond(*args, **kwargs):
        calls.append(1)
        body = BrokenBody() if len(calls) == 1 else BytesIO(b'{"error":"down"}')
        raise HTTPError("http://peer", 503, "unavailable", {}, body)

    monkeypatch.setattr(common, "urlopen", respond)
    assert common.HttpClient().request("GET", "http://peer") == (503, {"error": "down"})
    assert len(calls) == 2


SYNTHETIC = payment_request("synthetic-a", "synthetic-b", 10)


@pytest.mark.covers("1.6:AC-1", "1.6:AC-4")
def test_balance_sums_incoming_outgoing_and_self_transfers(estate):
    assert pay(estate)[0] == 201
    assert pay(estate, payment_request("acct-b", "acct-a", 250), "back")[0] == 201
    assert pay(estate, payment_request("acct-a", "acct-a", 50), "self")[0] == 201

    assert call(estate.url + "/balance?account=acct-a") == (200, {"account": "acct-a", "balance_cents": -1000})
    assert call(estate.url + "/balance?account=unknown")[1]["balance_cents"] == 0


@pytest.mark.covers("1.6:AC-2", "1.6:AC-4", "1.8:AC-1")
def test_synthetic_payments_are_validated_recorded_and_excluded_from_balances(estate):
    assert pay(estate)[0] == 201
    before = call(estate.url + "/balance?account=acct-a")[1]["balance_cents"]

    status, row = pay(estate, SYNTHETIC, "synth", synthetic="true")

    assert status == 201 and row["synthetic"] is True
    assert pay(estate, SYNTHETIC, "synth", synthetic="true") == (status, row)
    assert pay(estate, SYNTHETIC, "invalid")[0] == 400
    assert pay(estate, {**SYNTHETIC, "to_account": "acct-a"}, "mixed", synthetic="true")[0] == 400
    assert call(estate.url + "/balance?account=acct-a")[1]["balance_cents"] == before


@pytest.mark.covers("1.6:AC-3")
def test_a_legacy_unmarked_synthetic_row_replays_by_its_key(estate):
    legacy = estate.store.insert({**SYNTHETIC, "idempotency_key": "legacy"})

    assert pay(estate, SYNTHETIC, "legacy") == (201, legacy)
    estate.cache.values.clear()
    assert pay(estate, SYNTHETIC, "legacy") == (201, legacy)


@pytest.mark.covers("1.6:AC-1")
def test_balance_is_503_when_the_ledger_database_is_down(estate):
    estate.store.down = True

    assert call(estate.url + "/balance?account=acct-a")[0] == 503


def test_old_ledger_does_not_accept_synthetic_payment():
    class OldLedger(common.JsonHandler):
        def do_POST(self):
            if self.path == "/payments":
                self.send_json(201, {})
            else:
                self.not_found()

    cache, store = FakeCache(), FakeStore()
    with (
        running(OldLedger) as url,
        running(payments_svc.make_handler(cache, url, common.HttpClient(), store.daily_total)) as payments_url,
    ):
        body = payment_request("synthetic-a", "synthetic-b", 1)
        assert call(payments_url + "/payments", "POST", body, "key", synthetic="true")[0] == 502


@pytest.mark.live
@pytest.mark.covers("1.6:AC-4")
def test_live_balance_and_synthetic_isolation():
    url = _deployed_api_url()
    suffix = str(uuid.uuid4())
    account = "live-" + suffix
    body = payment_request(account, "live-peer-" + suffix, 7)
    assert call(url + "/payments", "POST", body, suffix)[0] == 201
    assert call(url + "/balance?account=" + account)[1]["balance_cents"] == -7
    synthetic = payment_request("synthetic-a-" + suffix, "synthetic-b-" + suffix, 1)
    status, row = call(url + "/payments", "POST", synthetic, "synthetic-" + suffix, synthetic="true")
    assert status == 201 and row["synthetic"]
    assert call(url + "/balance?account=" + account)[1]["balance_cents"] == -7


@pytest.mark.covers("1.6:AC-2")
def test_balance_sql_excludes_synthetic_rows_involving_ordinary_accounts():
    import sqlite3

    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE payments (from_account TEXT, to_account TEXT, amount_cents INTEGER, synthetic BOOLEAN, status TEXT DEFAULT 'settled')"
    )
    db.executemany(
        "INSERT INTO payments (from_account, to_account, amount_cents, synthetic) VALUES (?, ?, ?, ?)",
        [
            ("ordinary", "other", 12, False),
            ("other", "ordinary", 5, False),
            ("synthetic-a", "ordinary", 100, True),
            ("ordinary", "synthetic-b", 200, True),
        ],
    )
    sql = ledger_svc.BALANCE.replace("%s", "?")
    assert db.execute(sql, ("ordinary", "ordinary", False)).fetchone()[0] == -7
    assert db.execute(sql, ("synthetic-a", "synthetic-a", True)).fetchone()[0] == -100


def _frozen_clock():
    """A clock that never moves: a read never goes stale, so only the switch mode decides
    availability. Staleness has its own test (test_card_switch_fails_closed_when_read_stalls)."""
    return 0.0


@pytest.mark.covers("1.7:AC-1", "1.7:AC-2", "5.5:verify")
def test_pending_recovers_in_background_without_client_traffic():
    import time
    from threading import Event

    card = load("card_network")
    mode = {"value": "fail"}
    poller = card.ModePoller(lambda: mode["value"], interval=0.02, max_age=0.2, clock=_frozen_clock)
    poll_thread = poller.start()
    cache, store = FakeCache(), FakeStore()
    stop = Event()
    with ExitStack() as stack:
        card_url = stack.enter_context(running(card.make_handler(poller)))
        ledger_url = stack.enter_context(running(ledger_svc.make_handler(store)))
        client = common.HttpClient(timeout=0.2)
        payments_url = stack.enter_context(
            running(payments_svc.make_handler(cache, ledger_url, client, store.daily_total, card_url, client))
        )
        _, worker = payments_svc.start_worker(ledger_url, card_url, client, client, stop, interval=0.02)
        try:
            status, pending = call(payments_url + "/payments", "POST", VALID, "pending")
            assert status == 202 and pending["status"] == "pending_authorization"
            assert store.balance("acct-b") == 0
            mode["value"] = "ok"
            deadline = time.monotonic() + 3
            while store.balance("acct-b") != 1250 and time.monotonic() < deadline:
                stop.wait(0.02)
            assert store.balance("acct-b") == 1250
            status, settled = call(payments_url + "/payments", "POST", VALID, "pending")
            assert status == 201 and settled["payment_id"] == pending["payment_id"]
            assert settled["status"] == "settled"
        finally:
            stop.set()
            worker.join(timeout=2)
            poller.stop_event.set()
            poll_thread.join(timeout=2)


@pytest.mark.covers("1.7:AC-1")
def test_card_switch_fails_closed_when_read_stalls():
    from threading import Event

    card = load("card_network")
    now = [100.0]
    reader_started, release = Event(), Event()

    def stalled_source():
        reader_started.set()
        release.wait(2)
        return "ok"

    poller = card.ModePoller(lambda: "ok", max_age=0.05, clock=lambda: now[0])
    poller.poll()
    assert poller.available()
    poller.source = stalled_source
    thread = poller.start()
    try:
        assert reader_started.wait(2), "the poller never started its read"
        now[0] += 0.06  # past max_age while the read is still stalled
        assert not poller.available()
    finally:
        release.set()
        poller.stop_event.set()
        thread.join(timeout=2)
    # The stalled read finished, but it started before max_age ran out: still stale.
    assert not poller.available()


def test_unreachable_card_persists_pending_and_redis_failure_rejects(closed_port_url):
    cache, store = FakeCache(), FakeStore()
    with running(ledger_svc.make_handler(store)) as ledger_url:
        client = common.HttpClient(timeout=0.1)
        handler = payments_svc.make_handler(cache, ledger_url, client, store.daily_total, closed_port_url(), client)
        with running(handler) as url:
            status, row = call(url + "/payments", "POST", VALID, "unreachable")
            assert status == 202 and row["status"] == "pending_authorization"
            assert store.balance("acct-b") == 0
            cache.down = True
            assert call(url + "/payments", "POST", VALID, "unreachable")[0] == 503
            assert len(store.rows) == 1


def test_slow_card_times_out_and_persists_pending():
    import time
    from threading import Event

    gate = Event()

    class SlowCard(common.JsonHandler):
        def do_GET(self):
            gate.wait(1)
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_json(200, {"available": True})

    cache, store = FakeCache(), FakeStore()
    with ExitStack() as stack:
        card_url = stack.enter_context(running(SlowCard))
        ledger_url = stack.enter_context(running(ledger_svc.make_handler(store)))
        handler = payments_svc.make_handler(
            cache, ledger_url, common.HttpClient(), store.daily_total, card_url, common.HttpClient(timeout=0.05)
        )
        url = stack.enter_context(running(handler))
        started = time.monotonic()
        try:
            status, row = call(url + "/payments", "POST", VALID, "slow")
            assert status == 202 and row["status"] == "pending_authorization"
            assert time.monotonic() - started < 1
        finally:
            gate.set()


@pytest.mark.covers("1.7:AC-2")
def test_synthetic_pending_survives_worker_restart_and_concurrent_recovery():
    import time
    from threading import Event

    card = load("card_network")
    mode = {"value": "fail"}
    poller = card.ModePoller(lambda: mode["value"], interval=0.01, max_age=0.2, clock=_frozen_clock)
    poll_thread = poller.start()
    cache, store = FakeCache(), FakeStore()
    synthetic = payment_request("synthetic-a", "synthetic-b", 10)
    stops = []
    with ExitStack() as stack:
        card_url = stack.enter_context(running(card.make_handler(poller)))
        ledger_url = stack.enter_context(running(ledger_svc.make_handler(store)))
        client = common.HttpClient(timeout=0.2)
        url = stack.enter_context(
            running(payments_svc.make_handler(cache, ledger_url, client, store.daily_total, card_url, client))
        )
        try:
            stop, worker = payments_svc.start_worker(ledger_url, card_url, client, client, interval=0.02)
            stops.append((stop, worker))
            status, pending = call(url + "/payments", "POST", synthetic, "synthetic-pending", synthetic="true")
            assert status == 202 and pending["synthetic"] is True
            assert store.balance("synthetic-b") == 0
            stop.set()
            worker.join(timeout=2)
            assert not worker.is_alive()
            for _ in range(2):
                stops.append(payments_svc.start_worker(ledger_url, card_url, client, client, interval=0.02))
            mode["value"] = "ok"
            deadline = time.monotonic() + 3
            while store.balance("synthetic-b") != 10 and time.monotonic() < deadline:
                Event().wait(0.02)
            assert store.balance("synthetic-b") == 10
            assert store.balance("acct-b") == 0
            status, settled = call(url + "/payments", "POST", synthetic, "synthetic-pending", synthetic="true")
            assert status == 201 and settled["payment_id"] == pending["payment_id"]
            assert settled["status"] == "settled" and len(store.rows) == 1
        finally:
            for stop, worker in stops:
                stop.set()
                worker.join(timeout=2)
            poller.stop_event.set()
            poll_thread.join(timeout=2)


@pytest.mark.live
@pytest.mark.timeout(90)
@pytest.mark.covers("1.8:AC-1")
def test_live_catalog_probes_preserve_ordinary_balance():
    from recoverable.adapters.catalog import load_catalog
    from recoverable.adapters.probes.http import run_catalog_probes
    from recoverable.core.catalog import parse_catalog

    url = _deployed_api_url()
    account = "live-catalog-" + str(uuid.uuid4())
    before_status, before = call(url + "/balance?account=" + account)
    assert before_status == 200
    timelines = run_catalog_probes(url, parse_catalog(load_catalog(REPO_ROOT / "services.yaml")), duration=60)
    after_status, after = call(url + "/balance?account=" + account)
    assert after_status == 200 and after == before
    assert set(timelines) == {"make-a-payment", "view-balance"}
    for rows in timelines.values():
        assert len(rows) >= 59
        assert all(row["ok"] for row in rows), rows
