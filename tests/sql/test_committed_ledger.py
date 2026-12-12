"""The four saved queries over the committed ledger and graph, against their owners (AD-3), writing nothing."""

from __future__ import annotations

import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.core.model.graph import Graph
from tests.sql import test_controls_not_evidenced as controls_not_evidenced
from tests.sql import test_coverage as coverage
from tests.sql import test_latest_experiment_per_component as latest_experiment
from tests.sql import test_results_against_tolerance as results_against_tolerance
from tests.sql.test_latest_experiment_per_component import _hashes, _table, run  # noqa: F401 (fixture)

pytestmark = pytest.mark.covers("12.5:verify")

QUERIES = [
    latest_experiment.QUERY,
    results_against_tolerance.QUERY,
    controls_not_evidenced.QUERY,
    coverage.QUERY,
]
# Days after the newest committed record: at its own time, and once every record is stale.
AFTER = [0, 91]


def _utc(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _as_of(ledger: Path, days_after: int) -> datetime:
    return max(record.recorded_at for record in load_records(ledger)) + timedelta(days=days_after)


@pytest.fixture
def ledger(repo_root) -> Path:
    return repo_root / "evidence/ledger"


def _query(run, name: str, as_of: datetime) -> str:  # noqa: F811
    """The output of one query over the default, committed files."""
    code, out, err = run(name, "--as-of", _utc(as_of))
    assert (code, err) == (0, "")
    return out


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_latest_experiment_per_component_equals_parse_record(run, ledger, days_after):  # noqa: F811
    as_of = _as_of(ledger, days_after)

    header, *rows = _table(_query(run, latest_experiment.QUERY, as_of))

    assert header == latest_experiment.HEADER
    assert rows
    assert rows == latest_experiment._expected(ledger, as_of)


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_results_against_tolerance_equals_core_status(run, repo_root, ledger, days_after):  # noqa: F811
    as_of = _as_of(ledger, days_after)
    graph = Graph.model_validate_json((repo_root / "state/graph.json").read_bytes())
    # `core.status` answers for the graph's Dependencies; the query keeps every pair in the ledger.
    pairs = {(d.business_service, d.component) for d in graph.dependencies}

    header, *rows = _table(_query(run, results_against_tolerance.QUERY, as_of))

    assert header == results_against_tolerance.HEADER
    in_graph = [row for row in rows if (row[0], row[1]) in pairs]
    assert in_graph
    assert in_graph == results_against_tolerance._expected(graph, ledger, as_of)


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_controls_not_evidenced_equals_control_statuses(run, repo_root, ledger, days_after):  # noqa: F811
    as_of = _as_of(ledger, days_after)

    header, *rows = controls_not_evidenced._table(_query(run, controls_not_evidenced.QUERY, as_of))

    assert header == controls_not_evidenced.HEADER
    assert rows == controls_not_evidenced._expected(repo_root / "controls", ledger, as_of)
    if days_after:
        assert "Lapsed" in {row[1] for row in rows}


@pytest.mark.p2
@pytest.mark.parametrize("days_after", AFTER)
def test_coverage_equals_core_status(run, repo_root, ledger, days_after):  # noqa: F811
    as_of = _as_of(ledger, days_after)

    header, *rows = _table(_query(run, coverage.QUERY, as_of))

    assert header == coverage.HEADER
    assert rows == coverage._expected(repo_root / "state/graph.json", ledger, as_of)
    *_, (name, passing, total) = rows
    assert name == "(overall)" and int(total) > 0
    # Stale Results are not counted.
    assert (int(passing) == 0) == bool(days_after)


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True)


@pytest.mark.p1
def test_running_all_four_queries_leaves_the_ledger_unchanged(run, repo_root, ledger):  # noqa: F811
    status = ("status", "--porcelain", "--untracked-files=all", "--", "evidence/ledger")
    hashes, before = _hashes(ledger), _git(repo_root, *status)
    assert hashes and before.returncode == 0, before.stderr
    assert sorted(QUERIES) == sorted(path.stem for path in (repo_root / "sql/queries").glob("*.sql"))

    for name in QUERIES:
        _query(run, name, _as_of(ledger, 0))

    assert _hashes(ledger) == hashes
    assert _git(repo_root, *status).stdout == before.stdout
    # No committed record is modified or deleted; a new one not yet committed is not a modification.
    diff = _git(repo_root, "diff", "--quiet", "--diff-filter=a", "HEAD", "--", "evidence/ledger")
    assert diff.returncode == 0, diff.stderr
