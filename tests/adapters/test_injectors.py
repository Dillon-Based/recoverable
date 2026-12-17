"""The stub switch and FIS mechanisms on stubbed clients."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from recoverable.adapters.estate import EstateError
from recoverable.adapters.injectors import FisInjector, StubSwitchInjector, injector_for
from recoverable.core.experiment import ExperimentSpec

pytestmark = pytest.mark.p1
FAULT_DURATION_S = 60.0


def _spec(adapter: str = "stub_switch", name: str = "card-network", resources=("/recoverable/card-network/mode",)):
    return ExperimentSpec(
        name, "card-network", "third-party-outage", "stub-switch", adapter, FAULT_DURATION_S, tuple(resources)
    )


class Ssm:
    def __init__(self, fail_on: list[str] | None = None):
        self.history: list[str] = []
        self.fail_on = fail_on or []

    def put_parameter(self, **kw):
        if self.fail_on and self.fail_on[0] == kw["Value"]:
            self.fail_on.pop(0)
            raise ClientError({"Error": {"Code": "Throttling"}}, "PutParameter")
        self.history.append(kw["Value"])


def test_switch_goes_fail_then_ok():
    ssm = Ssm()
    injector = StubSwitchInjector(ssm, lambda s: None)
    handle = injector.start("card-network", _spec())
    injector.stop(handle)
    assert ssm.history == ["fail", "ok"]


def test_failing_start_writes_ok_and_raises():
    ssm = Ssm(fail_on=["fail"])
    with pytest.raises(ClientError):
        StubSwitchInjector(ssm, lambda s: None).start("card-network", _spec())
    assert ssm.history == ["ok"]


def test_stop_is_retried():
    ssm = Ssm(fail_on=["ok"])
    StubSwitchInjector(ssm, lambda s: None).stop("/p")
    assert ssm.history == ["ok"]


def test_stop_gives_up_after_three_attempts():
    ssm = Ssm(fail_on=["ok", "ok", "ok"])
    with pytest.raises(ClientError):
        StubSwitchInjector(ssm, lambda s: None).stop("/p")


def test_switch_needs_exactly_one_parameter():
    with pytest.raises(EstateError):
        StubSwitchInjector(Ssm()).start("card-network", _spec(resources=("rds:db/x",)))


class Fis:
    def __init__(self, templates, statuses=("running",)):
        self.templates = templates
        self.statuses = list(statuses)
        self.started: list[dict] = []
        self.stopped: list[str] = []

    def list_experiment_templates(self, **kw):
        return {"experimentTemplates": self.templates}

    def start_experiment(self, **kw):
        self.started.append(kw)
        return {"experiment": {"id": "EXP1"}}

    def get_experiment(self, id):
        return {
            "experiment": {"state": {"status": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]}}
        }

    def stop_experiment(self, id):
        self.stopped.append(id)


def _template(name="api", demo="true", ident="T1"):
    return {"id": ident, "tags": {"recoverable:demo": demo, "recoverable:experiment": name}}


def test_fis_starts_the_tagged_template_and_stops_while_running():
    fis = Fis([_template(), _template("redis", ident="T2")])
    injector = FisInjector(fis, lambda s: None)
    handle = injector.start("api", _spec("fis", "api", ("fis:experiment-template/api",)))
    injector.stop(handle)
    assert fis.started[0]["experimentTemplateId"] == "T1"
    assert fis.started[0]["tags"] == {"recoverable:demo": "true", "recoverable:experiment": "api"}
    assert fis.stopped == ["EXP1"]


@pytest.mark.parametrize("status", ["completed", "stopped", "failed", "cancelled"])
def test_fis_already_finished_counts_as_stopped(status):
    fis = Fis([], [status])
    FisInjector(fis, lambda s: None).stop("EXP1")
    assert fis.stopped == []


@pytest.mark.parametrize("templates", [[], [_template(ident="A"), _template(ident="B")], [_template(demo="false")]])
def test_fis_needs_exactly_one_template(templates):
    fis = Fis(templates)
    with pytest.raises(EstateError):
        FisInjector(fis).start("api", _spec("fis", "api"))
    assert fis.started == []


def test_injector_for_picks_by_adapter():
    def no_sleep(seconds):
        pass

    # Asserting on the clients, not the class, also catches the right injector wired to the wrong client.
    clients = {"ssm": Ssm(), "fis": Fis([_template()])}
    injector_for(_spec(), clients, no_sleep).start("card-network", _spec())
    assert (clients["ssm"].history, clients["fis"].started) == (["fail"], [])

    clients = {"ssm": Ssm(), "fis": Fis([_template()])}
    injector_for(_spec("fis", "api"), clients, no_sleep).start("api", _spec("fis", "api"))
    assert clients["ssm"].history == []
    assert [kw["experimentTemplateId"] for kw in clients["fis"].started] == ["T1"]

    with pytest.raises(ValueError, match="unknown adapter 'other'"):
        injector_for(_spec("other"), clients)


def test_fis_finds_the_template_on_a_later_page():
    class Paged(Fis):
        def list_experiment_templates(self, **kw):
            if kw.get("nextToken") == "p2":
                return {"experimentTemplates": [_template(ident="T-PAGE2")]}
            return {"experimentTemplates": [_template("redis", ident="T1")], "nextToken": "p2"}

    fis = Paged([])
    FisInjector(fis).start("api", _spec("fis", "api"))
    assert fis.started[0]["experimentTemplateId"] == "T-PAGE2"


def test_fis_pending_experiment_is_stopped():
    fis = Fis([], ["pending"])
    FisInjector(fis, lambda s: None).stop("EXP1")
    assert fis.stopped == ["EXP1"]
