import json
import re
from datetime import UTC, datetime, timedelta
from http.client import BadStatusLine, RemoteDisconnected
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from recoverable.adapters.probes.http import NoRedirect, payment_probe_once, probe_once, run_probe
from recoverable.cli import main as cli

# Catalog probes fire once per second.
PROBE_CADENCE_S = 1.0


@pytest.mark.covers("1.1:AC-2")
def test_probe_success_and_http_failure():
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    with patch("recoverable.adapters.probes.http.build_opener") as opener:
        opener.return_value.open.return_value = Response()
        assert probe_once("http://example.invalid") == (True, "HTTP 200")
        assert isinstance(opener.call_args.args[0], NoRedirect)
        opener.return_value.open.side_effect = URLError("offline")
        assert probe_once("http://example.invalid")[0] is False
        opener.return_value.open.side_effect = HTTPError("http://example.invalid", 302, "Found", {}, None)
        assert probe_once("http://example.invalid")[0] is False
    assert NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://other.invalid") is None


@pytest.mark.covers("1.1:AC-2", "1.12:verify")
def test_probe_reports_failures_and_continues_on_one_second_schedule():
    now = [0.0]
    lines = []
    results = iter([(True, "HTTP 200"), (False, "timeout"), (True, "HTTP 200")])
    starts = []

    def probe(target):
        starts.append(now[0])
        return next(results)

    def fake_sleep(seconds):
        now[0] += seconds
        if now[0] == 3:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_probe("http://example.invalid", probe=probe, report=lines.append, clock=lambda: now[0], sleep=fake_sleep)
    assert starts == [0, 1, 2]
    assert [line.split()[0] for line in lines] == ["SUCCESS", "FAILURE", "SUCCESS"]


class _Created:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


@pytest.mark.p2
def test_payment_probe_posts_one_synthetic_cent_under_a_new_key_each_time():
    with patch("recoverable.adapters.probes.http.build_opener") as opener:
        opener.return_value.open.return_value = _Created()
        results = [payment_probe_once("http://example.invalid/payments") for _ in range(2)]
    calls = opener.return_value.open.call_args_list
    first, second = (call.args[0] for call in calls)
    assert results == [(True, "HTTP 201")] * 2
    assert [call.kwargs["timeout"] for call in calls] == [1.0, 1.0]
    assert first.get_method() == "POST"
    assert first.get_header("X-recoverable-synthetic") == "true"
    assert first.get_header("Idempotency-key") != second.get_header("Idempotency-key")
    assert json.loads(first.data) == {
        "from_account": "synthetic-payer",
        "to_account": "synthetic-payee",
        "amount_cents": 1,
    }


@pytest.mark.p2
@pytest.mark.parametrize(
    "error",
    [
        HTTPError("http://example.invalid", 503, "Service Unavailable", {}, None),
        TimeoutError("timed out"),
        URLError("connection refused"),
        RemoteDisconnected("closed without response"),
        BadStatusLine("garbage"),
    ],
    ids=["503", "timeout", "connection-error", "disconnected", "bad-status-line"],
)
def test_payment_probe_counts_errors_as_failures(error):
    with patch("recoverable.adapters.probes.http.build_opener") as opener:
        opener.return_value.open.side_effect = error
        assert payment_probe_once("http://example.invalid/payments")[0] is False


@pytest.mark.p2
@pytest.mark.parametrize(
    ("flags", "used", "method"),
    [([], "probe_once", "GET"), (["--payment"], "payment_probe_once", "POST")],
    ids=["health-get", "payment-post"],
)
def test_probe_command_stamps_each_line_with_the_request_start(flags, used, method, monkeypatch, capsys):
    def one_pass(target, *, probe, report):
        ok, detail = probe(target)
        report(f"{'SUCCESS' if ok else 'FAILURE'} {target}: {detail}")

    monkeypatch.setattr(cli, "run_probe", one_pass)
    monkeypatch.setattr(cli, used, lambda target: (True, method))
    monkeypatch.setattr("sys.argv", ["recoverable", "probe", *flags, "http://example.invalid"])

    cli.main()

    line = capsys.readouterr().out
    assert re.fullmatch(
        rf"SUCCESS http://example\.invalid: \d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{{6}}Z {method}\n", line
    )


@pytest.mark.p2
def test_stamp_is_taken_before_the_request_runs():
    clock = [datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)]

    def slow(target):
        clock[0] += timedelta(seconds=1)
        return False, "timed out"

    assert cli.stamped(slow, now=lambda: clock[0])("x") == (False, "2026-12-08T10:00:00.000000Z timed out")


@pytest.mark.covers("1.8:AC-1", "1.8:AC-2")
def test_catalog_requests_and_timelines():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path
    from threading import Thread

    from recoverable.adapters.catalog import load_catalog
    from recoverable.adapters.probes.http import run_catalog_probes

    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("x-recoverable-synthetic"), None, None))
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(
                (self.path, self.headers.get("x-recoverable-synthetic"), self.headers.get("Idempotency-Key"), body)
            )
            self.send_response(202)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        catalog = load_catalog(Path("services.yaml"))
        result = run_catalog_probes(f"http://127.0.0.1:{server.server_port}/ignored", catalog, duration=1.3)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert set(result) == {"make-a-payment", "view-balance"}
    assert all(len(rows) == 2 and all(row["ok"] and row["offset_s"] >= 0 for row in rows) for rows in result.values())
    assert {row["status"] for row in result["make-a-payment"]} == {202}
    assert all(row[1] == "true" for row in seen)
    payments = [row for row in seen if row[0] == "/payments"]
    assert len({row[2] for row in payments}) == 2
    assert all(
        row[3] == {"from_account": "synthetic-payer", "to_account": "synthetic-payee", "amount_cents": 1}
        for row in payments
    )
    assert len([row for row in seen if row[0] == "/balance"]) == 2


class _FakeSchedule:
    """A clock that moves only when the scheduler waits or a probe says time passed."""

    def __init__(self):
        self.now = 100.0

    def clock(self):
        return self.now

    def wait(self, stop, seconds):
        if not stop.is_set():
            self.now += seconds
        return stop.is_set()


def _one_service_catalog(service="view-balance"):
    from pathlib import Path

    from recoverable.adapters.catalog import load_catalog

    catalog = load_catalog(Path("services.yaml"))
    return {**catalog, "services": {service: catalog["services"][service]}}


@pytest.mark.covers("1.8:AC-2")
def test_catalog_probes_start_on_a_one_second_cadence():
    from recoverable.adapters.probes.http import run_catalog_probes

    schedule = _FakeSchedule()
    result = run_catalog_probes(
        "http://example.invalid",
        _one_service_catalog(),
        duration=2.2,
        probe=lambda target, spec: (True, 200),
        clock=schedule.clock,
        wait=schedule.wait,
    )
    assert [row["offset_s"] for row in result["view-balance"]] == [0.0, PROBE_CADENCE_S, 2 * PROBE_CADENCE_S]


@pytest.mark.covers("1.8:AC-2")
def test_a_slow_catalog_probe_delays_the_next_start_without_a_burst():
    from recoverable.adapters.probes.http import run_catalog_probes

    schedule = _FakeSchedule()
    calls = []
    slow_s = 2.5  # the first request outlasts two cadence slots; the rest answer at once

    def first_slow(target, spec):
        calls.append(target)
        if len(calls) == 1:
            schedule.now += slow_s
        return True, 200

    result = run_catalog_probes(
        "http://example.invalid",
        _one_service_catalog(),
        duration=5.0,
        probe=first_slow,
        clock=schedule.clock,
        wait=schedule.wait,
    )
    # The missed slots are skipped, not fired back to back: the cadence restarts from 2.5 s.
    assert [row["offset_s"] for row in result["view-balance"]] == [0.0, slow_s, slow_s + 1.0, slow_s + 2.0]


@pytest.mark.covers("1.8:AC-2")
def test_a_hung_catalog_probe_does_not_stop_the_other_services():
    from pathlib import Path
    from threading import Event

    from recoverable.adapters.catalog import load_catalog
    from recoverable.adapters.probes.http import run_catalog_probes

    catalog = load_catalog(Path("services.yaml"))
    balances, released = [], []
    third_balance = Event()

    def slow(target, spec):
        # The first payment hangs until View balance has probed three times without it.
        if spec["method"] == "GET":
            balances.append(target)
            if len(balances) == 3:
                third_balance.set()
        elif not released:
            released.append(third_balance.wait(timeout=5))
        return True, 200

    result = run_catalog_probes("http://example.invalid", catalog, duration=2.2, probe=slow)
    # The cadence tests above own timing; this one asserts only what the handshake proves.
    assert released == [True]
    assert len(result["view-balance"]) >= 3
    assert len(result["make-a-payment"]) >= 1


@pytest.mark.covers("1.8:AC-2")
def test_a_catalog_worker_error_stops_the_run():
    from pathlib import Path

    from recoverable.adapters.catalog import load_catalog
    from recoverable.adapters.probes.http import run_catalog_probes

    def broken(target, spec):
        raise RuntimeError("worker broke")

    with pytest.raises(RuntimeError, match="worker broke"):
        run_catalog_probes("http://example.invalid", load_catalog(Path("services.yaml")), probe=broken)


def test_catalog_rejects_invalid_before_start():
    from recoverable.adapters.probes.http import run_catalog_probes

    with pytest.raises(ValueError, match="invalid catalog"):
        run_catalog_probes("http://example.invalid", {}, probe=lambda *args: pytest.fail("started"))


def _error_or_trickling_handler(client_done, hung_up):
    """`/slow` trickles one header byte every 50 ms until `client_done` (at most 200 bytes,
    10 s) and sets `hung_up` when the client cuts the connection; any other path answers
    503 at once."""
    from http.server import BaseHTTPRequestHandler

    def trickle_header(connection):
        connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
        for _ in range(200):
            if client_done.wait(timeout=0.05):
                return
            connection.sendall(b"x")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/slow":
                self.send_response(503)
                self.end_headers()
                return
            try:
                trickle_header(self.connection)
            except OSError:
                hung_up.set()  # the client hung up, as the deadline test expects

        def log_message(self, *args):
            pass

    return Handler


@pytest.mark.covers("1.8:AC-2")
def test_catalog_http_errors_and_total_header_deadline():
    import time
    from http.server import ThreadingHTTPServer
    from threading import Event, Thread

    from recoverable.adapters.probes.http import catalog_probe_once

    client_done, hung_up = Event(), Event()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _error_or_trickling_handler(client_done, hung_up))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        spec = {"method": "GET", "timeout_s": 0.3, "expect_status": [200]}
        assert catalog_probe_once(origin + "/error", spec) == (False, 503)
        spec["expect_status"] = [503]
        assert catalog_probe_once(origin + "/error", spec) == (True, 503)
        spec["timeout_s"] = 1.0
        start = time.monotonic()
        assert catalog_probe_once(origin + "/slow", spec) == (False, None)
        # The deadline, not the end of the 10 s trickle, ended the request.
        assert hung_up.wait(timeout=5)
        # One-sided on purpose: this can fail only if the deadline fires early.
        assert time.monotonic() - start >= 0.9
    finally:
        client_done.set()
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.mark.covers("1.8:AC-2")
def test_catalog_connection_error_has_null_status():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from recoverable.adapters.probes.http import catalog_probe_once

    server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = server.server_port
    server.server_close()
    spec = {"method": "GET", "timeout_s": 1.0, "expect_status": [200]}
    assert catalog_probe_once(f"http://127.0.0.1:{port}/", spec) == (False, None)
