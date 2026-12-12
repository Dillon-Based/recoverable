"""`recoverable sql coverage` against `core.status` on the same files (AD-3)."""

from __future__ import annotations

import hashlib
import json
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

pytestmark = pytest.mark.covers("12.4:verify")

QUERY = "coverage"
HEADER = ["business_service", "passing", "total"]
GRAPH = "tests/fixtures/discovery/graph.json"
MERGED = "merged"
RECORDED = datetime.fromisoformat("2026-09-01T12:00:00Z")


@pytest.fixture
def merged(repo_root, tmp_path) -> Path:
    """Every fixture ledger in one root."""
    root = tmp_path / MERGED
    for case in FIXTURE_LEDGER_CASES:
        shutil.copytree(repo_root / FIXTURES / case, root, dirs_exist_ok=True)
    return root


def _utc(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _newest(ledger: Path, default: datetime) -> datetime:
    return max((record.recorded_at for record in load_records(ledger)), default=default)


def _expected(graph: Path, ledger: Path, as_of: datetime) -> list[list[str]]:
    """The table's rows, worked out by `core.status` instead of SQL."""
    report = dependency_statuses(
        Graph.model_validate_json(graph.read_bytes()), load_records(ledger), as_of=as_of
    )
    coverages = [
        (service, report.coverage(service))
        for service in sorted({state.business_service for state in report.dependencies})
    ]
    coverages.append(("(overall)", report.overall))
    return [[name, str(coverage.passing), str(coverage.total)] for name, coverage in coverages]


def _rows(run, ledger: Path, graph: Path, as_of: datetime) -> list[list[str]]:  # noqa: F811
    """The rows `sql coverage` prints, checked against `core.status`, with both inputs left as they were."""
    before = _hashes(ledger), hashlib.sha256(graph.read_bytes()).hexdigest()

    code, out, err = run(QUERY, "--ledger", str(ledger), "--graph", str(graph), "--as-of", _utc(as_of))

    assert (code, err) == (0, "")
    header, *rows = _table(out)
    assert header == HEADER
    assert rows == _expected(graph, ledger, as_of)
    assert (_hashes(ledger), hashlib.sha256(graph.read_bytes()).hexdigest()) == before
    return rows


def _graph(repo_root: Path, tmp_path: Path, dependencies: list[dict]) -> Path:
    """A copy of the fixture graph holding `dependencies`."""
    document = json.loads((repo_root / GRAPH).read_text(encoding="utf-8"))
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(document | {"dependencies": dependencies}, indent=2), encoding="utf-8")
    return path


def _dependency(business_service: str, component: str, critical: bool = True) -> dict:
    return {
        "business_service": business_service,
        "component": component,
        "critical": critical,
        "noncritical_reason": None if critical else "a test reason",
    }


def _one(repo_root: Path, ledger: Path, n: int, at: datetime, **changes: object) -> None:
    """Record one Result for make-a-payment on postgres."""
    _record(
        repo_root,
        ledger,
        f"record-{n}",
        record_id=f"01M95KKAG0F1XT0RE00000000{n}",
        recorded_at=_utc(at),
        results=[result("make-a-payment", "postgres", **changes)],
    )


@pytest.fixture
def pair(repo_root, tmp_path) -> Path:
    """A graph with the one Critical Dependency `_one` records."""
    return _graph(repo_root, tmp_path, [_dependency("make-a-payment", "postgres")])


def _counted(count: int) -> list[list[str]]:
    return [["make-a-payment", str(count), "1"], ["(overall)", str(count), "1"]]


@pytest.mark.p2
@pytest.mark.parametrize("days_after", [1, 91])
@pytest.mark.parametrize("case", [*FIXTURE_LEDGER_CASES, MERGED])
def test_rows_equal_core_status(run, repo_root, merged, as_of, case, days_after):  # noqa: F811
    ledger = merged if case == MERGED else repo_root / FIXTURES / case
    at = _newest(ledger, as_of) + timedelta(days=days_after)

    _rows(run, ledger, repo_root / GRAPH, at)


@pytest.mark.p2
def test_the_base_fixtures_have_eight_of_nine(run, repo_root, as_of):  # noqa: F811
    rows = _rows(run, repo_root / FIXTURES / "full-coverage-one-failed", repo_root / GRAPH, as_of)

    assert rows == [["make-a-payment", "5", "6"], ["view-balance", "3", "3"], ["(overall)", "8", "9"]]


@pytest.mark.p2
def test_an_empty_ledger_counts_nothing(run, repo_root, tmp_path, as_of):  # noqa: F811
    ledger = tmp_path / "ledger"
    ledger.mkdir()

    rows = _rows(run, ledger, repo_root / GRAPH, as_of)

    assert rows == [["make-a-payment", "0", "6"], ["view-balance", "0", "3"], ["(overall)", "0", "9"]]


@pytest.mark.p2
def test_the_committed_graph_and_ledger_are_answered_from_the_repo_root(run, repo_root):  # noqa: F811
    graph, ledger = repo_root / "state/graph.json", repo_root / "evidence/ledger"
    before = _hashes(ledger), graph.read_bytes()
    newest = max(record.recorded_at for record in load_records(ledger))

    # No --graph or --ledger: the defaults.
    code, out, err = run(QUERY, "--as-of", _utc(newest))

    assert (code, err) == (0, "")
    assert _table(out) == [HEADER, *_expected(graph, ledger, newest)]
    assert (_hashes(ledger), graph.read_bytes()) == before


@pytest.mark.p1
@pytest.mark.parametrize(
    ("age", "count"),
    [
        (timedelta(days=90), 1),
        (timedelta(days=90, seconds=1), 0),
        (timedelta(days=91), 0),
    ],
)
def test_a_result_more_than_90_days_old_is_not_counted(run, repo_root, tmp_path, pair, age, count):  # noqa: F811
    ledger = tmp_path / "ledger"
    _one(repo_root, ledger, 1, RECORDED)

    assert _rows(run, ledger, pair, RECORDED + age) == _counted(count)


@pytest.mark.p2
def test_a_latest_aborted_result_is_not_counted(run, repo_root, tmp_path, pair):  # noqa: F811
    ledger = tmp_path / "ledger"
    _one(repo_root, ledger, 1, RECORDED)
    _one(repo_root, ledger, 2, RECORDED + timedelta(days=1), aborted=True, passed=False)

    assert _rows(run, ledger, pair, RECORDED + timedelta(days=2)) == _counted(0)


@pytest.mark.p2
@pytest.mark.parametrize(("seconds_before", "count"), [(0, 1), (1, 0)])
def test_as_of_cuts_off_later_records_and_counts_one_at_that_instant(
    run, repo_root, tmp_path, pair, seconds_before, count  # noqa: F811
):
    ledger = tmp_path / "ledger"
    newer = RECORDED + timedelta(days=1)
    _one(repo_root, ledger, 1, RECORDED, passed=False)
    _one(repo_root, ledger, 2, newer)

    assert _rows(run, ledger, pair, newer - timedelta(seconds=seconds_before)) == _counted(count)


@pytest.mark.p2
def test_of_two_records_at_one_instant_the_greater_record_id_wins(run, repo_root, tmp_path, pair):  # noqa: F811
    ledger = tmp_path / "ledger"
    _one(repo_root, ledger, 2, RECORDED, passed=False)
    _one(repo_root, ledger, 1, RECORDED)

    assert _rows(run, ledger, pair, RECORDED) == _counted(0)


@pytest.mark.p2
def test_only_critical_dependencies_in_the_graph_are_counted(run, repo_root, tmp_path):  # noqa: F811
    graph = _graph(
        repo_root,
        tmp_path,
        [
            _dependency("make-a-payment", "postgres"),
            _dependency("make-a-payment", "redis", critical=False),
            _dependency("view-balance", "postgres", critical=False),
        ],
    )
    ledger = tmp_path / "ledger"
    results = [
        result("make-a-payment", "postgres"),
        result("make-a-payment", "redis"),
        result("view-balance", "postgres"),
        result("view-balance", "api"),
    ]
    _record(repo_root, ledger, "one", recorded_at=_utc(RECORDED), results=results)

    assert _rows(run, ledger, graph, RECORDED) == _counted(1)


@pytest.mark.p2
def test_a_graph_without_critical_dependencies_gives_the_overall_row_only(run, repo_root, tmp_path, as_of):  # noqa: F811
    ledger = repo_root / FIXTURES / "one-failed-result"

    assert _rows(run, ledger, _graph(repo_root, tmp_path, []), as_of) == [["(overall)", "0", "0"]]


@pytest.mark.p2
def test_a_graph_path_with_glob_characters_reads_that_file(run, repo_root, tmp_path, as_of):  # noqa: F811
    folder = tmp_path / "it's [1]*?"
    folder.mkdir()
    graph = _graph(repo_root, folder, [_dependency("view-balance", "postgres")])
    # What the unescaped name would match instead.
    (tmp_path / "it's 1").mkdir()
    _graph(repo_root, tmp_path / "it's 1", [])

    rows = _rows(run, repo_root / FIXTURES / "full-coverage-one-failed", graph, as_of)

    assert rows == [["view-balance", "1", "1"], ["(overall)", "1", "1"]]


@pytest.mark.p2
@pytest.mark.parametrize(
    "content",
    [
        None,
        b"",
        b"not JSON",
        b"{}",
        b'{"dependencies": null}',
        b'{"dependencies": 5}',
        b'[{"dependencies": []}]',
        b'{"dependencies": []}{"dependencies": []}',
    ],
)
def test_an_unusable_graph_is_named_and_gives_no_rows(run, repo_root, tmp_path, content):  # noqa: F811
    graph = tmp_path / "graph.json"
    if content is not None:
        graph.write_bytes(content)
    ledger = repo_root / FIXTURES / "one-failed-result"

    code, out, err = run(QUERY, "--ledger", str(ledger), "--graph", str(graph))

    assert (code, out) == (1, "")
    assert str(graph) in err
    assert "Traceback" not in err


@pytest.mark.p2
@pytest.mark.parametrize(
    "query", ["controls-not-evidenced", "latest-experiment-per-component", "results-against-tolerance"]
)
def test_a_query_that_reads_no_graph_runs_without_one(run, repo_root, tmp_path, as_of, query):  # noqa: F811
    args = (query, "--ledger", str(repo_root / FIXTURES / "one-failed-result"), "--as-of", _utc(as_of))
    expected = run(*args)

    assert run(*args, "--graph", str(tmp_path / "missing.json")) == expected
    assert expected[0] == 0 and len(_table(expected[1])) > 1
