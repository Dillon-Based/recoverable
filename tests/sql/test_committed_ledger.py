"""The four saved queries over the committed ledger and graph, against their owners (AD-3), writing nothing."""

from __future__ import annotations

import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.core.model.graph import Graph
from tests.support.ledger_sql import (
    CONTROLS_NOT_EVIDENCED,
    CONTROLS_NOT_EVIDENCED_HEADER,
    COVERAGE,
    COVERAGE_HEADER,
    LATEST_EXPERIMENT,
    LATEST_EXPERIMENT_HEADER,
    RESULTS_AGAINST_TOLERANCE,
    RESULTS_AGAINST_TOLERANCE_HEADER,
    expected_controls_not_evidenced,
    expected_coverage,
    expected_latest_experiments,
    expected_results_against_tolerance,
    hashes,
    table,
    utc,
)

pytestmark = pytest.mark.covers("12.5:verify")

QUERIES = [
    LATEST_EXPERIMENT,
    RESULTS_AGAINST_TOLERANCE,
    CONTROLS_NOT_EVIDENCED,
    COVERAGE,
]
# Days after the newest committed record: at its own time, and once every record is stale.
AFTER = [0, 91]


def _as_of(ledger: Path, days_after: int) -> datetime:
    return max(record.recorded_at for record in load_records(ledger)) + timedelta(days=days_after)


@pytest.fixture
def ledger(repo_root) -> Path:
    return repo_root / "evidence/ledger"


def _query(run, name: str, as_of: datetime) -> str:
    """The output of one query over the default, committed files."""
    code, out, err = run(name, "--as-of", utc(as_of))
    assert (code, err) == (0, "")
    return out


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_latest_experiment_per_component_equals_parse_record(run, ledger, days_after):
    as_of = _as_of(ledger, days_after)

    header, *rows = table(_query(run, LATEST_EXPERIMENT, as_of))

    assert header == LATEST_EXPERIMENT_HEADER
    assert rows
    assert rows == expected_latest_experiments(ledger, as_of)


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_results_against_tolerance_equals_core_status(run, repo_root, ledger, days_after):
    as_of = _as_of(ledger, days_after)
    graph = Graph.model_validate_json((repo_root / "state/graph.json").read_bytes())
    # `core.status` answers for the graph's Dependencies; the query keeps every pair in the ledger.
    pairs = {(d.business_service, d.component) for d in graph.dependencies}

    header, *rows = table(_query(run, RESULTS_AGAINST_TOLERANCE, as_of))

    assert header == RESULTS_AGAINST_TOLERANCE_HEADER
    in_graph = [row for row in rows if (row[0], row[1]) in pairs]
    assert in_graph
    assert in_graph == expected_results_against_tolerance(graph, ledger, as_of)


@pytest.mark.p2
@pytest.mark.parametrize(("days_after", "statuses"), [(0, set()), (91, {"Lapsed"})])
def test_controls_not_evidenced_equals_control_statuses(run, repo_root, ledger, days_after, statuses):
    as_of = _as_of(ledger, days_after)

    header, *rows = table(_query(run, CONTROLS_NOT_EVIDENCED, as_of))

    assert header == CONTROLS_NOT_EVIDENCED_HEADER
    assert rows == expected_controls_not_evidenced(repo_root / "controls", ledger, as_of)
    assert {row[1] for row in rows} == statuses


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_coverage_equals_core_status(run, repo_root, ledger, days_after):
    as_of = _as_of(ledger, days_after)

    header, *rows = table(_query(run, COVERAGE, as_of))

    assert header == COVERAGE_HEADER
    assert rows == expected_coverage(repo_root / "state/graph.json", ledger, as_of)
    *_, (name, passing, total) = rows
    assert name == "(overall)" and int(total) > 0
    # Stale Results are not counted.
    assert (int(passing) == 0) == bool(days_after)


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True)


@pytest.mark.p1
def test_running_all_four_queries_leaves_the_ledger_unchanged(run, repo_root, ledger):
    status = ("status", "--porcelain", "--untracked-files=all", "--", "evidence/ledger")
    contents, before = hashes(ledger), _git(repo_root, *status)
    assert contents and before.returncode == 0, before.stderr
    assert sorted(QUERIES) == sorted(path.stem for path in (repo_root / "sql/queries").glob("*.sql"))

    for name in QUERIES:
        _query(run, name, _as_of(ledger, 0))

    assert hashes(ledger) == contents
    assert _git(repo_root, *status).stdout == before.stdout
    # No committed record is modified or deleted; a new one not yet committed is not a modification.
    diff = _git(repo_root, "diff", "--quiet", "--diff-filter=a", "HEAD", "--", "evidence/ledger")
    assert diff.returncode == 0, diff.stderr
