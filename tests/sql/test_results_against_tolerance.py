"""`recoverable sql results-against-tolerance` against `core.status` on the same files (AD-3)."""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.core.model.graph import Graph
from recoverable.core.status import dependency_statuses
from tests.builders import FIXTURE_LEDGER_CASES, result
from tests.sql.test_latest_experiment_per_component import (
    FIXTURES,
    _hashes,
    _record,
    _table,
    run,  # noqa: F401 (fixture)
)

pytestmark = [pytest.mark.p2, pytest.mark.covers("12.2:verify")]

QUERY = "results-against-tolerance"
HEADER = [
    "business_service",
    "component",
    "record_id",
    "recorded_at",
    "disruption_duration_s",
    "disruption_bound",
    "impact_tolerance_s",
    "passed",
    "aborted",
]
MERGED = "merged"


@pytest.fixture
def merged(repo_root, tmp_path) -> Path:
    """Every fixture ledger in one root."""
    root = tmp_path / MERGED
    for case in FIXTURE_LEDGER_CASES:
        shutil.copytree(repo_root / FIXTURES / case, root, dirs_exist_ok=True)
    return root


@pytest.fixture
def graph(repo_root) -> Graph:
    """The graph whose Critical Dependencies cover every fixture Result."""
    return Graph.model_validate_json((repo_root / "tests/fixtures/discovery/graph.json").read_bytes())


def _expected(graph: Graph, ledger: Path, as_of: datetime) -> list[list[str]]:
    """The table's rows, worked out by `core.status` instead of SQL."""
    records = load_records(ledger)
    by_id = {record.record_id: record for record in records}
    rows = []
    for state in dependency_statuses(graph, records, as_of=as_of).dependencies:
        latest = state.latest
        if latest is None:
            continue
        # `LatestResult` has no Impact Tolerance: it is in the record the Result came from.
        [tolerance] = [
            r.impact_tolerance_s
            for r in by_id[latest.record_id].body.results
            if (r.business_service, r.component) == (state.business_service, state.component)
        ]
        rows.append(
            [
                state.business_service,
                state.component,
                latest.record_id,
                _utc(latest.recorded_at),
                str(latest.disruption_duration_s),
                "at-least" if latest.aborted else "measured",
                str(tolerance),
                "true" if latest.passed else "false",
                "true" if latest.aborted else "false",
            ]
        )
    return rows


def _utc(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize("case", [*FIXTURE_LEDGER_CASES, MERGED])
def test_rows_equal_the_latest_result_per_dependency(run, repo_root, merged, graph, as_of, case):  # noqa: F811
    ledger = merged if case == MERGED else repo_root / FIXTURES / case
    before = _hashes(ledger)

    code, out, err = run(QUERY, "--ledger", str(ledger), "--as-of", _utc(as_of))

    assert (code, err) == (0, "")
    assert _table(out) == [HEADER, *_expected(graph, ledger, as_of)]
    assert _hashes(ledger) == before


def test_each_pair_keeps_its_own_newest_result(run, repo_root, tmp_path, graph, as_of):  # noqa: F811
    ledger = tmp_path / "ledger"
    older, newer, tied = (f"01M95KKAG0F1XT0RE00000000{n}" for n in (1, 2, 3))
    both = [result("make-a-payment", "postgres"), result("view-balance", "postgres")]
    _record(repo_root, ledger, "older", record_id=older, recorded_at="2026-12-01T00:00:00Z", results=both)
    only_payment = [result("make-a-payment", "postgres", disruption_duration_s=20.0)]
    _record(repo_root, ledger, "newer", record_id=newer, recorded_at="2026-12-02T00:00:00Z", results=only_payment)
    # Same instant as `newer`: the greater record_id wins.
    again = [result("make-a-payment", "postgres", disruption_duration_s=30.0)]
    _record(repo_root, ledger, "a-tied", record_id=tied, recorded_at="2026-12-02T00:00:00Z", results=again)

    code, out, _ = run(QUERY, "--ledger", str(ledger), "--as-of", _utc(as_of))

    assert code == 0
    assert _table(out) == [HEADER, *_expected(graph, ledger, as_of)]
    assert [(row[0], row[2]) for row in _table(out)[1:]] == [("make-a-payment", tied), ("view-balance", older)]


def test_an_aborted_result_is_a_lower_bound(run, repo_root, as_of):  # noqa: F811
    ledger = repo_root / FIXTURES / "one-aborted-result"
    before = _hashes(ledger)

    code, out, _ = run(QUERY, "--ledger", str(ledger), "--as-of", _utc(as_of))

    assert code == 0
    payment, balance = _table(out)[1:]
    assert payment[:2] == ["make-a-payment", "postgres"]
    assert payment[4:] == ["359.0", "at-least", "180.0", "false", "true"]
    assert balance[:2] == ["view-balance", "postgres"]
    assert balance[4:] == ["1.0", "measured", "180.0", "true", "false"]
    assert _hashes(ledger) == before


@pytest.mark.parametrize("seconds_before", [0, 1])
def test_as_of_cuts_off_later_records_and_counts_one_at_that_instant(
    run, merged, graph, seconds_before  # noqa: F811
):
    newer = datetime.fromisoformat("2026-11-07T12:00:00Z")
    as_of = newer - timedelta(seconds=seconds_before)
    before = _hashes(merged)

    code, out, _ = run(QUERY, "--ledger", str(merged), "--as-of", _utc(as_of))

    assert code == 0
    assert _table(out) == [HEADER, *_expected(graph, merged, as_of)]
    expected_at = "2026-08-09T12:00:00Z" if seconds_before else "2026-11-07T12:00:00Z"
    assert [row[3] for row in _table(out)[1:]] == [expected_at] * 2
    assert _hashes(merged) == before


def test_a_business_service_without_a_result_has_no_row(run, repo_root, tmp_path, as_of):  # noqa: F811
    ledger = tmp_path / "ledger"
    _record(repo_root, ledger, "one", results=[result("view-balance", "postgres")])

    code, out, _ = run(QUERY, "--ledger", str(ledger), "--as-of", _utc(as_of))

    assert code == 0
    assert [row[0] for row in _table(out)[1:]] == ["view-balance"]


@pytest.mark.parametrize("case", [None, "framework-without-records"])
def test_a_ledger_without_experiment_records_gives_the_header_only(run, repo_root, tmp_path, case):  # noqa: F811
    ledger = tmp_path if case is None else repo_root / FIXTURES / case
    before = _hashes(ledger)

    code, out, err = run(QUERY, "--ledger", str(ledger))

    assert (code, err) == (0, "")
    assert _table(out) == [HEADER]
    assert _hashes(ledger) == before
