"""`recoverable sql results-against-tolerance` against `core.status` on the same files (AD-3)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from recoverable.core.model.graph import Graph
from tests.builders import FIXTURE_LEDGER_CASES, result
from tests.support.ledger_sql import (
    FIXTURES,
    GRAPH,
    MERGED,
    expected_results_against_tolerance,
    hashes,
    table,
    utc,
    write_record,
)
from tests.support.ledger_sql import RESULTS_AGAINST_TOLERANCE as QUERY
from tests.support.ledger_sql import RESULTS_AGAINST_TOLERANCE_HEADER as HEADER

pytestmark = [pytest.mark.p2, pytest.mark.covers("12.2:verify")]


@pytest.fixture
def graph(repo_root) -> Graph:
    """The graph whose Critical Dependencies cover every fixture Result."""
    return Graph.model_validate_json((repo_root / GRAPH).read_bytes())


@pytest.mark.parametrize("case", [*FIXTURE_LEDGER_CASES, MERGED])
def test_rows_equal_the_latest_result_per_dependency(run, repo_root, merged, graph, as_of, case):
    ledger = merged if case == MERGED else repo_root / FIXTURES / case
    before = hashes(ledger)

    code, out, err = run(QUERY, "--ledger", str(ledger), "--as-of", utc(as_of))

    assert (code, err) == (0, "")
    assert table(out) == [HEADER, *expected_results_against_tolerance(graph, ledger, as_of)]
    assert hashes(ledger) == before


def test_each_pair_keeps_its_own_newest_result(run, repo_root, tmp_path, graph, as_of):
    ledger = tmp_path / "ledger"
    older, newer, tied = (f"01M95KKAG0F1XT0RE00000000{n}" for n in (1, 2, 3))
    both = [result("make-a-payment", "postgres"), result("view-balance", "postgres")]
    write_record(repo_root, ledger, "older", record_id=older, recorded_at="2026-12-01T00:00:00Z", results=both)
    only_payment = [result("make-a-payment", "postgres", disruption_duration_s=20.0)]
    write_record(repo_root, ledger, "newer", record_id=newer, recorded_at="2026-12-02T00:00:00Z", results=only_payment)
    # Same instant as `newer`: the greater record_id wins.
    again = [result("make-a-payment", "postgres", disruption_duration_s=30.0)]
    write_record(repo_root, ledger, "a-tied", record_id=tied, recorded_at="2026-12-02T00:00:00Z", results=again)

    code, out, _ = run(QUERY, "--ledger", str(ledger), "--as-of", utc(as_of))

    assert code == 0
    assert table(out) == [HEADER, *expected_results_against_tolerance(graph, ledger, as_of)]
    assert [(row[0], row[2]) for row in table(out)[1:]] == [("make-a-payment", tied), ("view-balance", older)]


def test_an_aborted_result_is_a_lower_bound(run, repo_root, as_of):
    ledger = repo_root / FIXTURES / "one-aborted-result"
    before = hashes(ledger)

    code, out, _ = run(QUERY, "--ledger", str(ledger), "--as-of", utc(as_of))

    assert code == 0
    payment, balance = table(out)[1:]
    assert payment[:2] == ["make-a-payment", "postgres"]
    assert payment[4:] == ["359.0", "at-least", "180.0", "false", "true"]
    assert balance[:2] == ["view-balance", "postgres"]
    assert balance[4:] == ["1.0", "measured", "180.0", "true", "false"]
    assert hashes(ledger) == before


@pytest.mark.parametrize("seconds_before", [0, 1])
def test_as_of_cuts_off_later_records_and_counts_one_at_that_instant(run, merged, graph, seconds_before):
    newer = datetime.fromisoformat("2026-11-07T12:00:00Z")
    as_of = newer - timedelta(seconds=seconds_before)
    before = hashes(merged)

    code, out, _ = run(QUERY, "--ledger", str(merged), "--as-of", utc(as_of))

    assert code == 0
    assert table(out) == [HEADER, *expected_results_against_tolerance(graph, merged, as_of)]
    expected_at = "2026-08-09T12:00:00Z" if seconds_before else "2026-11-07T12:00:00Z"
    assert [row[3] for row in table(out)[1:]] == [expected_at] * 2
    assert hashes(merged) == before


def test_a_business_service_without_a_result_has_no_row(run, repo_root, tmp_path, as_of):
    ledger = tmp_path / "ledger"
    write_record(repo_root, ledger, "one", results=[result("view-balance", "postgres")])

    code, out, _ = run(QUERY, "--ledger", str(ledger), "--as-of", utc(as_of))

    assert code == 0
    assert [row[0] for row in table(out)[1:]] == ["view-balance"]


@pytest.mark.parametrize("case", [None, "framework-without-records"])
def test_a_ledger_without_experiment_records_gives_the_header_only(run, repo_root, tmp_path, case):
    ledger = tmp_path if case is None else repo_root / FIXTURES / case
    before = hashes(ledger)

    code, out, err = run(QUERY, "--ledger", str(ledger))

    assert (code, err) == (0, "")
    assert table(out) == [HEADER]
    assert hashes(ledger) == before
