"""The checked-in fixture ledgers that later epics test against."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records, write_record
from tests import builders

pytestmark = pytest.mark.p1


@pytest.fixture
def ledgers(repo_root: Path) -> Path:
    return repo_root / "tests/fixtures/ledgers"


def _files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*.jsonl")}


def _all_records(ledgers: Path):
    return [record for case in builders.FIXTURE_LEDGER_CASES for record in load_records(ledgers / case)]


@pytest.mark.covers("2.9:AC-1")
def test_the_case_folders_are_exactly_the_named_ones(ledgers):
    assert sorted(path.name for path in ledgers.iterdir() if path.is_dir()) == sorted(builders.FIXTURE_LEDGER_CASES)


@pytest.mark.parametrize("case", builders.FIXTURE_LEDGER_CASES)
@pytest.mark.covers("2.9:AC-1", "2.9:AC-2")
def test_every_file_loads_and_is_written_back_unchanged(ledgers, tmp_path, case):
    records = load_records(ledgers / case)

    for record in records:
        write_record(tmp_path, record)

    files = _files(ledgers / case)
    assert len(records) == len(files) > 0
    assert _files(tmp_path) == files


@pytest.mark.parametrize(("case", "days"), [("records-30-days-old", 30), ("records-120-days-old", 120)])
@pytest.mark.covers("2.9:AC-3")
def test_aged_records_are_exactly_that_old(ledgers, as_of, case, days):
    records = load_records(ledgers / case)

    assert sorted(record.kind for record in records) == ["discovery", "experiment"]
    assert {as_of - record.recorded_at for record in records} == {timedelta(days=days)}


@pytest.mark.covers("2.9:AC-3")
def test_one_framework_has_no_records(ledgers):
    records = load_records(ledgers / "framework-without-records")

    controls = [control for record in records for control in record.controls]
    assert controls
    assert not [control for control in controls if control.startswith("dora:")]


@pytest.mark.parametrize(("case", "failed"), [("one-failed-result", 1), ("two-failed-results", 2)])
@pytest.mark.covers("2.9:AC-3")
def test_failed_result_cases(ledgers, case, failed):
    records = load_records(ledgers / case)

    results = [result for record in records for result in record.body.results]
    assert [result.passed for result in results].count(False) == failed


@pytest.mark.covers("2.9:AC-4")
def test_record_ids_and_run_ids_are_unique_across_cases(ledgers):
    records = _all_records(ledgers)

    for ids in ([r.record_id for r in records], [r.run_id for r in records]):
        assert len(ids) == len(set(ids))


@pytest.mark.covers("2.9:AC-4")
def test_every_stamped_control_is_allowlisted(ledgers, repo_map):
    allowed = {control for framework in repo_map.frameworks for control in framework.allowlist}

    stamped = {control for record in _all_records(ledgers) for control in record.controls}

    assert stamped <= allowed


@pytest.mark.covers("2.9:AC-4")
def test_every_result_is_a_dependency_in_the_fixture_graph(ledgers, graph_json):
    graph = json.loads(graph_json)
    dependencies = {(d["business_service"], d["component"]) for d in graph["dependencies"]}

    results = {
        (result.business_service, result.component)
        for record in _all_records(ledgers)
        if record.kind == "experiment"
        for result in record.body.results
    }

    assert results
    assert results <= dependencies
