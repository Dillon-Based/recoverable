"""The Experiment runner on fakes, the card-network entry and the ledger it writes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.ledger_store import load_records, write_record
from recoverable.core.catalog import impact_tolerances
from recoverable.core.disruption import disruption_duration
from recoverable.core.experiment import (
    BaselineNotReached,
    ExperimentSpec,
    parse_experiments,
    run_experiment,
)
from tests.fakes import FakeClock, FakeFaultInjector, FakeTagReader, ScriptedProbeSource

pytestmark = pytest.mark.p0

BASELINE = "S" * 30
SERVICE = "make-a-payment"


@pytest.fixture
def spec(repo_root: Path) -> ExperimentSpec:
    return parse_experiments(load_catalog(repo_root / "experiments.yaml"))["card-network"]


@pytest.fixture
def discovery_graph(repo_root: Path) -> bytes:
    return (repo_root / "tests/fixtures/discovery/graph.json").read_bytes()


@pytest.fixture
def run(spec, discovery_graph, repo_root, repo_map, as_of, new_id, tmp_path):
    def _run(
        script: str,
        *,
        raise_at: dict[str, int] | None = None,
        target: ExperimentSpec | None = None,
        scripts: dict[str, str] | None = None,
        latency_s: float = 0.0,
        tolerances: dict[str, float] | None = None,
    ):
        clock = FakeClock()
        injector = FakeFaultInjector(clock)
        probes = ScriptedProbeSource(
            scripts or {SERVICE: script}, raise_at=raise_at, clock=clock, latency_s=latency_s
        )
        tolerances = tolerances or impact_tolerances(load_catalog(repo_root / "services.yaml"))
        written = []

        def sink(record):
            written.append(record)
            write_record(tmp_path, record)

        try:
            record = run_experiment(
                target or spec, discovery_graph, tolerances, injector, probes,
                FakeTagReader(), clock, repo_map,
                run_id=new_id(), record_id=new_id(), sink=sink,
            )
        except BaseException:
            _run.injector, _run.written = injector, written
            raise
        _run.injector, _run.written = injector, written
        return record

    return _run


def test_card_network_entry(spec) -> None:
    assert (spec.fault_type, spec.mechanism, spec.adapter) == (
        "third-party-outage", "stub-switch", "stub_switch",
    )
    assert spec.fault_duration_s == 60
    assert spec.resources == ("/recoverable/card-network/mode",)


def test_happy_path_writes_one_record(run, tmp_path) -> None:
    record = run(BASELINE + "S")
    assert run.injector.names == ["start", "stop"]
    [stored] = load_records(tmp_path)
    assert stored == record
    [result] = record.body.results
    assert (result.business_service, result.disruption_duration_s, result.passed) == (SERVICE, 0, True)
    timeline = record.body.probe_timelines[SERVICE]
    assert timeline[0].offset_s == 0 and timeline[-1].offset_s == 60 and len(timeline) == 61
    # The stored timeline reproduces the Result.
    samples = [o.model_dump() for o in timeline]
    assert disruption_duration(samples, record.body.ended_at.timestamp() - record.body.started_at.timestamp())[0] == result.disruption_duration_s


@pytest.mark.parametrize(
    ("fault_script", "duration"),
    [("FSSS", 1.0), ("FSSFSSS", 4.0)],
)
def test_blip_and_flapping(run, fault_script, duration) -> None:
    record = run(BASELINE + fault_script)
    [result] = record.body.results
    assert result.disruption_duration_s == duration and result.passed


def test_late_recovery_fails_over_tolerance(run) -> None:
    record = run(BASELINE + "F" * 200 + "S")
    [result] = record.body.results
    assert result.disruption_duration_s == 200 and not result.passed and not result.aborted
    assert not record.body.aborted
    assert run.injector.names == ["start", "stop"]


def test_never_recovers_aborts_at_ceiling(run) -> None:
    record = run(BASELINE + "F")
    [result] = record.body.results
    assert record.body.aborted and result.aborted and not result.passed
    assert result.disruption_duration_s == 600
    assert run.injector.names == ["start", "stop"]


def test_failing_baseline(run, tmp_path) -> None:
    with pytest.raises(BaselineNotReached):
        run("S" * 29 + "F")
    assert run.injector.calls == [] and run.written == []
    assert not list(tmp_path.rglob("*.jsonl"))


def test_probe_source_raises_mid_run(run, tmp_path) -> None:
    with pytest.raises(RuntimeError):
        run(BASELINE + "S", raise_at={SERVICE: 40})
    assert run.injector.names == ["start", "stop"] and run.written == []
    assert not list(tmp_path.rglob("*.jsonl"))


@pytest.mark.parametrize("target", ["not-a-component", "redis-missing"])
def test_unknown_or_unused_target(run, spec, target) -> None:
    bad = replace(spec, target_component=target)
    with pytest.raises(ValueError, match=target):
        run(BASELINE, target=bad)
    assert run.injector.calls == []


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"fault_duration_s": 0}, "fault_duration_s"),
        ({"fault_duration_s": "60"}, "fault_duration_s"),
        ({"resources": []}, "resources"),
        ({"mechanism": ""}, "mechanism"),
        ({"fault_duration_s": True}, "fault_duration_s"),
        ({"fault_duration_s": float("inf")}, "fault_duration_s"),
        ({"fault_duration_s": 601}, "fault_duration_s"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_parse_rejects(repo_root, change, field) -> None:
    data = load_catalog(repo_root / "experiments.yaml")
    data["card-network"].update(change)
    with pytest.raises(ValueError, match=field):
        parse_experiments(data)


def test_fault_stops_at_its_duration_not_after_recovery(run) -> None:
    run(BASELINE + "S" * 5 + "F" * 80 + "S")
    start, stop = run.injector.times
    assert (stop - start).total_seconds() == 60
    assert run.injector.calls[1] == ("stop", "handle-card-network")


def test_parse_rejects_missing_key_and_bad_shapes(repo_root) -> None:
    data = load_catalog(repo_root / "experiments.yaml")
    del data["card-network"]["adapter"]
    with pytest.raises(ValueError, match="adapter"):
        parse_experiments(data)
    with pytest.raises(ValueError, match="mapping"):
        parse_experiments({})
    with pytest.raises(ValueError, match="mapping"):
        parse_experiments({"card-network": ["x"]})


def test_stored_timeline_reproduces_a_failed_result(run) -> None:
    record = run(BASELINE + "S" * 3 + "F" * 5 + "S")
    [result] = record.body.results
    ended = (record.body.ended_at - record.body.started_at).total_seconds()
    samples = [s.model_dump() for s in record.body.probe_timelines[SERVICE]]
    assert result.disruption_duration_s == 5
    assert disruption_duration(samples, ended)[0] == result.disruption_duration_s


def test_slow_probes_keep_the_one_second_grid(run) -> None:
    record = run(BASELINE + "S", latency_s=0.4)
    offsets = [s.offset_s for s in record.body.probe_timelines[SERVICE]]
    assert offsets == [float(n) for n in range(61)]
    start, stop = run.injector.times
    assert (stop - start).total_seconds() == 60.4  # stop follows the 60 s Probe, which takes 0.4 s


def test_two_services_probe_until_both_recover(run, spec) -> None:
    record = run(
        "",
        target=replace(spec, name="api", target_component="api"),
        scripts={
            "make-a-payment": BASELINE + "FSSS",
            "view-balance": BASELINE + "F" * 70 + "S",
        },
    )
    results = {r.business_service: r for r in record.body.results}
    assert results["make-a-payment"].disruption_duration_s == 1
    assert results["view-balance"].disruption_duration_s == 70
    assert run.injector.names == ["start", "stop"]
    assert record.body.probe_timelines["make-a-payment"][-1].offset_s >= 70


def test_missing_tolerance_refuses_before_any_fault(run) -> None:
    with pytest.raises(ValueError, match=SERVICE):
        run(BASELINE, tolerances={"view-balance": 180.0})
    assert run.injector.calls == []


def test_impact_tolerances_read_seconds(repo_root) -> None:
    tolerances = impact_tolerances(load_catalog(repo_root / "services.yaml"))
    assert tolerances == {"make-a-payment": 180.0, "view-balance": 180.0}
