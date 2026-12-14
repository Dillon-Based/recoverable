"""`core.status`: Dependency Status and Coverage from the Evidence Ledger (AD-3, P1-019)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.core.evidence import build_experiment_record
from recoverable.core.model.graph import Graph
from recoverable.core.status import DependencyStatus, dependency_statuses
from tests import builders

pytestmark = pytest.mark.p1

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
GRAPH_JSON = (ROOT / "tests/fixtures/discovery/graph.json").read_bytes()
GRAPH = Graph.model_validate_json(GRAPH_JSON)
PAIRS = sorted((d.business_service, d.component) for d in GRAPH.dependencies if d.critical)


@pytest.fixture
def experiment(repo_map, new_id):
    """An Experiment Record recorded `age` before AS_OF, with one Result per (service, component)."""

    def build(age: timedelta, pairs=PAIRS, *, passed=True, aborted=False, duration=12.5, **record):
        results = [
            builders.result(s, c, passed=passed and not aborted, aborted=aborted, disruption_duration_s=duration)
            for s, c in pairs
        ]
        services = {s for s, _ in pairs}
        return build_experiment_record(
            GRAPH_JSON,
            target_component="postgres",
            fault_type="db-failover",
            mechanism="aws:rds:reboot-db-instances",
            started_at=AS_OF - age - timedelta(minutes=2),
            ended_at=AS_OF - age - timedelta(minutes=1),
            aborted=aborted,
            results=results,
            probe_timelines={s: builders.probe_timeline("SFFSSS") for s in services},
            record_id=record.get("record_id") or new_id(),
            run_id=new_id(),
            as_of=AS_OF - age,
            control_map=repo_map,
        )

    return build


def _statuses(records, as_of=AS_OF):
    return dependency_statuses(GRAPH, records, as_of=as_of)


def test_fixture_graph_has_nine_critical_dependencies():
    assert len(PAIRS) == 9


@pytest.mark.covers("4.2:verify")
def test_no_records_is_all_untested_and_zero_coverage():
    report = _statuses([])
    assert {d.status for d in report.dependencies} == {DependencyStatus.UNTESTED}
    assert all(d.latest is None for d in report.dependencies)
    assert str(report.overall) == "0/9"


@pytest.mark.parametrize(
    ("days", "status"),
    [(89, DependencyStatus.PASSING), (90, DependencyStatus.PASSING), (91, DependencyStatus.STALE)],
)
@pytest.mark.covers("4.2:verify")
def test_staleness_boundary(experiment, days, status):
    report = _statuses([experiment(timedelta(days=days))])
    assert {d.status for d in report.dependencies} == {status}


def test_failed_result_that_is_old_is_stale_not_failing(experiment):
    report = _statuses([experiment(timedelta(days=91), passed=False)])
    assert {d.status for d in report.dependencies} == {DependencyStatus.STALE}


@pytest.mark.covers("4.2:verify")
def test_failed_and_aborted_results_are_failing(experiment):
    assert {d.status for d in _statuses([experiment(timedelta(days=1), passed=False)]).dependencies} == {
        DependencyStatus.FAILING
    }
    aborted = _statuses([experiment(timedelta(days=1), aborted=True)])
    assert {d.status for d in aborted.dependencies} == {DependencyStatus.FAILING}
    assert all(d.latest.aborted for d in aborted.dependencies)


@pytest.mark.parametrize(("failing", "coverage"), [(0, "9/9"), (1, "8/9"), (2, "7/9")])
@pytest.mark.covers("4.2:verify", "5.6:verify")
def test_overall_coverage(experiment, failing, coverage):
    records = [experiment(timedelta(days=5), PAIRS[failing:])]
    if failing:
        records.append(experiment(timedelta(days=5), PAIRS[:failing], passed=False))
    report = _statuses(records)
    assert str(report.overall) == coverage
    assert sum(d.status is DependencyStatus.FAILING for d in report.dependencies) == failing


def test_coverage_per_business_service(experiment):
    one_failed = [experiment(timedelta(days=5), PAIRS[1:]), experiment(timedelta(days=5), PAIRS[:1], passed=False)]
    report = _statuses(one_failed)
    first = PAIRS[0][0]
    other = next(s for s, _ in PAIRS if s != first)
    assert str(report.coverage(first)) == f"{sum(s == first for s, _ in PAIRS) - 1}/{sum(s == first for s, _ in PAIRS)}"
    assert str(report.coverage(other)) == f"{sum(s == other for s, _ in PAIRS)}/{sum(s == other for s, _ in PAIRS)}"


def test_latest_result_wins_and_later_records_are_ignored(experiment):
    older = experiment(timedelta(days=20), passed=False)
    newer = experiment(timedelta(days=2))
    future = experiment(timedelta(days=-3), passed=False)
    report = _statuses([older, newer, future])
    assert {d.status for d in report.dependencies} == {DependencyStatus.PASSING}
    assert {d.latest.record_id for d in report.dependencies} == {newer.record_id}
    assert str(_statuses([older, newer, future], AS_OF + timedelta(days=4)).overall) == "0/9"


def test_result_for_another_pair_does_not_count(experiment):
    report = _statuses([experiment(timedelta(days=1), PAIRS[:1])])
    assert [d.status for d in report.dependencies].count(DependencyStatus.PASSING) == 1
    assert [d.status for d in report.dependencies].count(DependencyStatus.UNTESTED) == 8


def test_non_critical_dependency_is_not_counted():
    rows = [d.model_dump(mode="json", by_alias=True) for d in GRAPH.dependencies]
    rows[0].update(critical=False, noncritical_reason="optional")
    data = json.loads(GRAPH_JSON)
    data["dependencies"] = rows
    graph = Graph.model_validate_json(json.dumps(data))
    assert str(dependency_statuses(graph, [], as_of=AS_OF).overall) == "0/8"


def test_discovery_records_are_ignored(repo_root):
    records = load_records(repo_root / "tests/fixtures/ledgers/framework-without-records")
    assert [r.kind for r in records] == ["discovery"]
    assert {d.status for d in _statuses(records).dependencies} == {DependencyStatus.UNTESTED}


def test_naive_as_of_is_rejected():
    with pytest.raises(ValueError, match="as_of"):
        dependency_statuses(GRAPH, [], as_of=datetime(2026, 12, 7))  # noqa: DTZ001 - naive on purpose: it is refused


def test_one_failed_result_fixture(repo_root):
    records = load_records(repo_root / "tests/fixtures/ledgers/one-failed-result")
    report = _statuses(records)
    failed = [d for d in report.dependencies if d.status is DependencyStatus.FAILING]
    assert [(d.business_service, d.component) for d in failed] == [("make-a-payment", "postgres")]
    assert failed[0].latest.recorded_at == datetime(2026, 12, 6, 12, tzinfo=UTC)
