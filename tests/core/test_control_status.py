"""Control Status computed from stamped records at an injected `as_of` (AD-3, P1-007)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records
from recoverable.core.evidence import ControlStatus, build_discovery_record, control_statuses
from recoverable.core.model.control_map import ControlLink, ControlMap, Framework

pytestmark = pytest.mark.p1

CASES = (
    "records-30-days-old",
    "records-120-days-old",
    "framework-without-records",
    "one-failed-result",
    "two-failed-results",
)


def _map(*controls: str) -> ControlMap:
    links = tuple(
        ControlLink(
            record_kind="discovery",
            control=control,
            rationale="why",
            citation="where",
            verified_against={"source": "where", "date": date(2026, 12, 8)},
        )
        for control in controls
    )
    framework = Framework(framework_id="fw", allowlist=controls, links=links)
    return ControlMap(version="a" * 40, frameworks=(framework,))


@pytest.fixture
def repo_map(repo_root: Path) -> ControlMap:
    return load_control_map(repo_root / "controls")


@pytest.fixture
def ledger(repo_root: Path):
    return lambda case: load_records(repo_root / "tests/fixtures/ledgers" / case)


@pytest.fixture
def record_aged(repo_root: Path, as_of, new_id):
    graph_json = (repo_root / "tests/fixtures/graph/graph.json").read_bytes()

    def _record(age: timedelta, control: str = "fw:A"):
        return build_discovery_record(
            graph_json,
            record_id=new_id(),
            run_id=new_id(),
            as_of=as_of - age,
            control_map=_map(control),
        )

    return _record


@pytest.mark.parametrize(
    ("case", "status", "discovery_id", "experiment_id", "latest"),
    [
        (
            "records-30-days-old",
            "Evidenced",
            "01M6TY2FG0F1XT0RE000000001",
            "01M6TY2FG0F1XT0RE000000003",
            "2026-11-07T12:00:00Z",
        ),
        (
            "records-120-days-old",
            "Lapsed",
            "01KZK69SG0F1XT0RE000000005",
            "01KZK69SG0F1XT0RE000000007",
            "2026-08-09T12:00:00Z",
        ),
    ],
)
def test_fixture_ledger_status(
    ledger, repo_map, as_of, case, status, discovery_id, experiment_id, latest
):
    rows = control_statuses(ledger(case), control_map=repo_map, as_of=as_of)

    by_control = {row.control: row for row in rows}
    recorded_at = datetime.fromisoformat(latest)
    for control, record_id in (
        ("nist-csf-2.0:ID.AM", discovery_id),
        ("dora:Art.24", experiment_id),
    ):
        row = by_control[control]
        assert (row.status, row.record_ids, row.latest_recorded_at) == (
            status,
            (record_id,),
            recorded_at,
        )


def test_framework_without_records_has_no_evidence(ledger, repo_map, as_of):
    rows = control_statuses(
        ledger("framework-without-records"), control_map=repo_map, as_of=as_of
    )

    dora = [row for row in rows if row.control.startswith("dora:")]
    assert dora
    assert {(row.status, row.record_ids, row.latest_recorded_at) for row in dora} == {
        ("No Evidence", (), None)
    }


@pytest.mark.parametrize("case", CASES)
def test_one_row_per_allowlisted_control_sorted_by_id(ledger, repo_map, as_of, case):
    rows = control_statuses(ledger(case), control_map=repo_map, as_of=as_of)

    allowlisted = {control for f in repo_map.frameworks for control in f.allowlist}
    assert [row.control for row in rows] == sorted(allowlisted)


def test_record_order_does_not_change_the_result(ledger, repo_map, as_of):
    # Merged, so that some Controls have several evidencing records to reorder.
    records = [record for case in CASES for record in ledger(case)]

    first = control_statuses(records, control_map=repo_map, as_of=as_of)
    second = control_statuses(reversed(records), control_map=repo_map, as_of=as_of)

    assert first == second


@pytest.mark.parametrize(
    ("age", "status"),
    [
        (timedelta(days=89), ControlStatus.EVIDENCED),
        (timedelta(days=90), ControlStatus.EVIDENCED),
        (timedelta(days=90, seconds=1), ControlStatus.LAPSED),
        (timedelta(days=91), ControlStatus.LAPSED),
    ],
)
def test_90_day_boundary(record_aged, as_of, age, status):
    (row,) = control_statuses([record_aged(age)], control_map=_map("fw:A"), as_of=as_of)

    assert row.status is status


@pytest.mark.parametrize("newest_first", [False, True])
def test_old_and_new_records_both_evidence(record_aged, as_of, newest_first):
    old = record_aged(timedelta(days=120))
    new = record_aged(timedelta(days=30))
    records = [new, old] if newest_first else [old, new]

    (row,) = control_statuses(records, control_map=_map("fw:A"), as_of=as_of)

    assert row.status is ControlStatus.EVIDENCED
    assert row.record_ids == tuple(sorted((old.record_id, new.record_id)))
    assert row.latest_recorded_at == as_of - timedelta(days=30)


def test_record_after_as_of_is_ignored(record_aged, as_of):
    later = record_aged(timedelta(seconds=-1))

    (row,) = control_statuses([later], control_map=_map("fw:A"), as_of=as_of)

    assert (row.status, row.record_ids, row.latest_recorded_at) == ("No Evidence", (), None)


def test_record_at_as_of_counts(record_aged, as_of):
    at = record_aged(timedelta(0))
    later = record_aged(timedelta(seconds=-1))

    (row,) = control_statuses([at, later], control_map=_map("fw:A"), as_of=as_of)

    assert (row.status, row.record_ids, row.latest_recorded_at) == (
        "Evidenced",
        (at.record_id,),
        as_of,
    )


def test_unknown_stamp_adds_no_row(record_aged, as_of):
    record = record_aged(timedelta(days=1), control="fw:GONE")

    rows = control_statuses([record], control_map=_map("fw:A"), as_of=as_of)

    assert [(row.control, row.status) for row in rows] == [("fw:A", "No Evidence")]


def test_unlinked_control_keeps_its_stamped_evidence(record_aged, as_of):
    record = record_aged(timedelta(days=1))
    unlinked = Framework(framework_id="fw", allowlist=("fw:A",), links=())
    control_map = ControlMap(version="b" * 40, frameworks=(unlinked,))

    (row,) = control_statuses([record], control_map=control_map, as_of=as_of)

    assert (row.status, row.record_ids) == ("Evidenced", (record.record_id,))


def test_empty_ledger_has_no_evidence(repo_map, as_of):
    rows = control_statuses([], control_map=repo_map, as_of=as_of)

    assert rows
    assert {(row.status, row.record_ids, row.latest_recorded_at) for row in rows} == {
        ("No Evidence", (), None)
    }


def test_naive_as_of_is_refused(repo_map, as_of):
    with pytest.raises(ValueError, match="as_of"):
        control_statuses([], control_map=repo_map, as_of=as_of.replace(tzinfo=None))
