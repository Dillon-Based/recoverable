"""`recoverable experiment` end to end on stubbed AWS clients and a local HTTP server."""

from __future__ import annotations

import shutil
import signal
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from recoverable.adapters.ledger_store import load_records
from recoverable.cli.experiment import experiment
from tests.fakes import FakeClock

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.p1


class Switch:
    mode = "ok"


@pytest.fixture
def api():
    switch = Switch()
    switch.mode = "ok"

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, ok_status):
            self.send_response(ok_status if switch.mode == "ok" else 503)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            self._reply(201)

        def do_GET(self):
            self._reply(200)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield switch, f"127.0.0.1:{server.server_port}"
    server.shutdown()


def _probe(url, spec):
    request = urllib.request.Request(url, data=b"{}" if spec["method"] == "POST" else None, method=spec["method"])
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    return status in spec["expect_status"], status


class Ssm:
    def __init__(self, switch, tags, put_error=None):
        self.switch, self.tags, self.put_error = switch, tags, put_error
        self.history: list[str] = []
        self.put_error_left = 1

    def list_tags_for_resource(self, **kw):
        return {"TagList": self.tags}

    def put_parameter(self, **kw):
        if self.put_error == kw["Value"] and self.put_error_left:
            self.put_error_left -= 1
            raise ClientError({"Error": {"Code": "Throttling"}}, "PutParameter")
        self.history.append(kw["Value"])
        self.switch.mode = kw["Value"]


class RecordingClient:
    """A client that accepts no call: any method use is recorded, then raises."""

    def __init__(self):
        self.calls: list[str] = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args, **kw):
            self.calls.append(name)
            raise AssertionError(f"unexpected call: {name}")

        return call


class Elb:
    def __init__(self, dns):
        self.dns = dns

    def describe_load_balancers(self, Names):
        return {"LoadBalancers": [{"DNSName": self.dns}]}


class Tagging:
    def get_resources(self, **kw):
        return {
            "ResourceTagMappingList": [{"ResourceARN": "a", "Tags": [{"Key": "recoverable:demo", "Value": "true"}]}]
        }


class Sts:
    def get_caller_identity(self):
        return {"Account": "1"}


DEMO = [{"Key": "recoverable:demo", "Value": "true"}]


@pytest.fixture
def estate(tmp_path, api):
    switch, dns = api
    (tmp_path / "state").mkdir()
    shutil.copy(ROOT / "tests/fixtures/discovery/graph.json", tmp_path / "state/graph.json")
    return tmp_path, switch, dns


def _run(estate, *, component="card-network", variant=None, tags=DEMO, put_error=None, probe=_probe, clock=None, **kw):
    root, switch, dns = estate
    ssm = Ssm(switch, tags, put_error)
    fis = RecordingClient()
    _run.ssm, _run.fis = ssm, fis  # still reachable when the command exits through SystemExit
    clients = {"elbv2": Elb(dns), "ssm": ssm, "fis": fis, "sts": Sts(), "tagging": Tagging()}
    clock = clock or FakeClock()
    kw.setdefault("templates", ROOT / "templates/runbook")
    kw.setdefault("graph", root / "state/graph.json")
    experiment(
        component,
        variant,
        experiments=ROOT / "experiments.yaml",
        catalog=ROOT / "tests/fixtures/services-180.yaml",
        controls=ROOT / "controls",
        ledger=root / "ledger",
        out=root / "runbooks",
        clients=clients,
        clock=clock,
        probe=probe,
        sleep=lambda s: None,
        **kw,
    )
    return ssm


@pytest.fixture
def card_network_run(estate, capsys):
    """One card-network Experiment: the estate root, the switch's history and what it printed."""
    ssm = _run(estate)
    return estate[0], ssm.history, capsys.readouterr().out


@pytest.mark.covers("5.4:AC-1")
def test_card_network_sets_the_switch_to_fail_then_ok(card_network_run):
    _, history, _ = card_network_run
    assert history == ["fail", "ok"]


@pytest.mark.covers("5.4:AC-1")
def test_card_network_records_one_passing_result(card_network_run):
    root, _, _ = card_network_run
    [record] = load_records(root / "ledger")
    assert record.body.target_component == "card-network"
    assert {r.business_service for r in record.body.results} == {"make-a-payment"}
    assert [r.passed for r in record.body.results] == [True]  # recovered within the tolerance


@pytest.mark.covers("5.4:AC-1")
def test_card_network_refreshes_only_its_runbook(card_network_run):
    root, _, _ = card_network_run
    [record] = load_records(root / "ledger")
    assert sorted(p.name for p in (root / "runbooks").iterdir()) == ["make-a-payment.md"]
    text = (root / "runbooks/make-a-payment.md").read_text()
    assert record.recorded_at.strftime("%Y-%m-%d") in text and "Passing" in text


@pytest.mark.covers("5.4:AC-1")
def test_card_network_prints_the_result(card_network_run):
    _, _, out = card_network_run
    assert "make-a-payment: Passed" in out


@pytest.mark.covers("5.4:AC-2")
def test_interrupt_mid_fault_restores_the_switch_and_records_nothing(estate):
    root, switch, _ = estate

    def interrupting(url, spec):
        if switch.mode == "fail":
            raise KeyboardInterrupt
        return _probe(url, spec)

    with pytest.raises(SystemExit) as exc:
        _run(estate, probe=interrupting)
    assert exc.value.code == 130
    assert switch.mode == "ok"
    assert not (root / "ledger").exists()


def test_failing_start_writes_ok_and_exits_1(estate, capsys):
    root, switch, _ = estate
    with pytest.raises(SystemExit) as exc:
        _run(estate, put_error="fail")
    assert exc.value.code == 1
    assert switch.mode == "ok"
    assert "Throttling" in capsys.readouterr().err
    assert not (root / "ledger").exists()


def test_stop_that_raises_once_is_retried(estate):
    ssm = _run(estate, put_error="ok")
    assert ssm.history == ["fail", "ok"]


@pytest.mark.covers("5.4:AC-3")
def test_untagged_makes_no_fault_call(estate, capsys):
    root, switch, _ = estate
    with pytest.raises(SystemExit) as exc:
        _run(estate, tags=[])
    assert exc.value.code == 1
    assert "recoverable:demo" in capsys.readouterr().err
    assert not (root / "ledger").exists()
    # P0-001 through the real adapters: no fault call reached either mechanism client.
    assert _run.ssm.history == []  # no PutParameter, so the switch was never written
    assert _run.fis.calls == []  # no FIS call
    assert switch.mode == "ok"


@pytest.mark.parametrize(
    ("component", "variant"),
    [("redis", "api"), ("card-network", "nope"), ("nope", None)],
)
def test_mismatch_or_unknown_entry_calls_nothing(estate, component, variant, capsys):
    accessed = []

    class Clients:
        def __getitem__(self, key):
            accessed.append(key)
            raise AssertionError("AWS was called")

    with pytest.raises(SystemExit) as exc:
        experiment(
            component,
            variant,
            experiments=ROOT / "experiments.yaml",
            catalog=ROOT / "tests/fixtures/services-180.yaml",
            graph=estate[0] / "state/graph.json",
            clients=Clients(),
        )
    assert exc.value.code == 1
    assert accessed == []
    err = capsys.readouterr().err
    assert "targets" in err or "no Experiment named" in err


def test_a_probe_that_stays_down_after_recovery_is_a_recorded_failure(estate, capsys):
    root, switch, _ = estate
    # The service stays down for 200 s after the switch is back, past the 180 s tolerance.
    clock = FakeClock()
    started = {}

    def slow(url, spec):
        if switch.mode == "fail":
            started.setdefault("at", clock.now())
        if "at" in started and (clock.now() - started["at"]).total_seconds() < 260:
            return False, 503
        return _probe(url, spec)

    _run(estate, probe=slow, clock=clock)
    [record] = load_records(root / "ledger")
    assert [r.passed for r in record.body.results] == [False]
    assert "Failed" in capsys.readouterr().out


@pytest.mark.covers("5.1:AC-2")
def test_a_probe_that_never_succeeds_misses_the_baseline(estate, capsys):
    root, switch, _ = estate
    with pytest.raises(SystemExit) as exc:
        _run(estate, probe=lambda url, spec: (False, 503))
    assert exc.value.code == 1
    assert switch.mode == "ok"
    assert not (root / "ledger").exists()


@pytest.mark.covers("5.4:AC-2")
def test_sigterm_mid_fault_rolls_back_and_restores_the_handler(estate):
    root, switch, _ = estate
    previous = signal.getsignal(signal.SIGTERM)

    def terminating(url, spec):
        if switch.mode == "fail":
            signal.raise_signal(signal.SIGTERM)
        return _probe(url, spec)

    with pytest.raises(SystemExit) as exc:
        _run(estate, probe=terminating)
    assert exc.value.code == 130
    assert switch.mode == "ok"
    assert signal.getsignal(signal.SIGTERM) == previous
    assert not (root / "ledger").exists()


def test_main_dispatches_experiment(monkeypatch):
    import recoverable.cli.experiment as module
    from recoverable.cli.main import main

    calls = []
    monkeypatch.setattr(module, "experiment", lambda *args: calls.append(args))
    monkeypatch.setattr(sys, "argv", ["recoverable", "experiment", "redis", "--variant", "x"])
    main()
    assert calls == [("redis", "x")]


def test_missing_graph_writes_nothing(estate):
    root = estate[0]
    with pytest.raises(SystemExit) as exc:
        _run(estate, graph=root / "state/none.json")
    assert exc.value.code == 1
    assert not (root / "ledger").exists() and estate[1].mode == "ok"


def test_runbook_failure_keeps_the_record(estate, capsys):
    root = estate[0]
    with pytest.raises(SystemExit) as exc:
        _run(estate, templates=root / "no-templates")
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "recoverable runbooks" in err and "ledger" in err
    assert len(load_records(root / "ledger")) == 1
