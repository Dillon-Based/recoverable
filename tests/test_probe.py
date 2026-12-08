from datetime import UTC, datetime, timedelta
from http.client import BadStatusLine, RemoteDisconnected
import json
import re
from urllib.error import HTTPError, URLError
from unittest.mock import patch

import pytest

from recoverable.adapters.probes.http import NoRedirect, payment_probe_once, probe_once, run_probe
from recoverable.cli import main as cli


def test_probe_success_and_http_failure():
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
    with patch("recoverable.adapters.probes.http.build_opener") as opener:
        opener.return_value.open.return_value = Response()
        assert probe_once("http://example.invalid") == (True, "HTTP 200")
        assert isinstance(opener.call_args.args[0], NoRedirect)
        opener.return_value.open.side_effect = URLError("offline")
        assert probe_once("http://example.invalid")[0] is False
        opener.return_value.open.side_effect = HTTPError("http://example.invalid", 302, "Found", {}, None)
        assert probe_once("http://example.invalid")[0] is False
    assert NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://other.invalid") is None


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
        run_probe("http://example.invalid", probe=probe, report=lines.append,
                  clock=lambda: now[0], sleep=fake_sleep)
    assert starts == [0, 1, 2]
    assert [line.split()[0] for line in lines] == ["SUCCESS", "FAILURE", "SUCCESS"]


class _Created:
    status = 201
    def __enter__(self): return self
    def __exit__(self, *args): pass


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
        "from_account": "synthetic-payer", "to_account": "synthetic-payee", "amount_cents": 1,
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
    "flags, used, method",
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
