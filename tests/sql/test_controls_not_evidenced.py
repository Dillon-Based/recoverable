"""`recoverable sql controls-not-evidenced` against `core.evidence.control_statuses` on the same files (AD-3)."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records
from recoverable.core.evidence import ControlStatus, control_statuses
from tests.builders import FIXTURE_LEDGER_CASES
from tests.sql.test_latest_experiment_per_component import (
    FIXTURES,
    _hashes,
    _record,
    run,  # noqa: F401 (fixture)
)

pytestmark = pytest.mark.covers("12.3:verify")

QUERY = "controls-not-evidenced"
HEADER = ["control", "status", "latest_recorded_at"]
MERGED = "merged"


@pytest.fixture
def merged(repo_root, tmp_path) -> Path:
    """Every fixture ledger in one root."""
    root = tmp_path / MERGED
    for case in FIXTURE_LEDGER_CASES:
        shutil.copytree(repo_root / FIXTURES / case, root, dirs_exist_ok=True)
    return root


def _table(stdout: str) -> list[list[str]]:
    # Two spaces or more: `No Evidence` holds one. An empty date leaves two cells.
    return [re.split(r" {2,}", line) for line in stdout.splitlines()]


def _utc(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _expected(controls: Path, ledger: Path, as_of: datetime) -> list[list[str]]:
    """The table's rows, worked out by `control_statuses` instead of SQL."""
    rows = control_statuses(load_records(ledger), control_map=load_control_map(controls), as_of=as_of)
    return [
        [row.control, row.status.value, *([_utc(row.latest_recorded_at)] if row.latest_recorded_at else [])]
        for row in rows
        if row.status != ControlStatus.EVIDENCED
    ]


def _allowlisted(controls: Path) -> list[str]:
    return sorted({c for f in load_control_map(controls).frameworks for c in f.allowlist})


def _rows(run, ledger: Path, as_of: datetime, controls: Path) -> list[list[str]]:  # noqa: F811
    """Run the query; check it against the owner and that the ledger is untouched; return the rows."""
    before = _hashes(ledger)

    code, out, err = run(QUERY, "--ledger", str(ledger), "--as-of", _utc(as_of), "--controls", str(controls))

    assert (code, err) == (0, "")
    header, *rows = _table(out)
    assert header == HEADER
    assert rows == _expected(controls, ledger, as_of)
    assert _hashes(ledger) == before
    return rows


@pytest.mark.p1
@pytest.mark.parametrize("case", [*FIXTURE_LEDGER_CASES, MERGED])
def test_rows_equal_the_controls_the_owner_does_not_call_evidenced(run, repo_root, merged, as_of, case):  # noqa: F811
    ledger = merged if case == MERGED else repo_root / FIXTURES / case

    _rows(run, ledger, as_of, repo_root / "controls")


@pytest.mark.p1
@pytest.mark.parametrize(
    ("case", "stamped_rows"),
    [("records-30-days-old", None), ("records-120-days-old", ["Lapsed", "2026-08-09T12:00:00Z"])],
)
def test_stamped_controls_are_listed_only_once_lapsed(run, repo_root, as_of, case, stamped_rows):  # noqa: F811
    ledger = repo_root / FIXTURES / case
    stamped = {control for record in load_records(ledger) for control in record.controls}
    never = set(_allowlisted(repo_root / "controls")) - stamped
    assert stamped and never

    rows = _rows(run, ledger, as_of, repo_root / "controls")

    expected = {control: ["No Evidence"] for control in never}
    if stamped_rows:
        expected |= {control: stamped_rows for control in stamped}
    assert {row[0]: row[1:] for row in rows} == expected


@pytest.mark.p1
@pytest.mark.parametrize(("past", "listed"), [(timedelta(0), False), (timedelta(seconds=1), True)])
def test_a_control_lapses_one_second_after_90_days(run, repo_root, tmp_path, as_of, past, listed):  # noqa: F811
    ledger = tmp_path / "ledger"
    recorded_at = _utc(as_of - timedelta(days=90) - past)
    _record(repo_root, ledger, "one", recorded_at=recorded_at, controls=["dora:Art.24"])

    rows = _rows(run, ledger, as_of, repo_root / "controls")

    found = [row for row in rows if row[0] == "dora:Art.24"]
    assert found == ([["dora:Art.24", "Lapsed", recorded_at]] if listed else [])


@pytest.mark.p2
@pytest.mark.parametrize("seconds_after", [0, 1])
def test_a_record_after_as_of_does_not_count(run, repo_root, tmp_path, as_of, seconds_after):  # noqa: F811
    ledger = tmp_path / "ledger"
    recorded_at = _utc(as_of + timedelta(seconds=seconds_after))
    _record(repo_root, ledger, "one", recorded_at=recorded_at, controls=["dora:Art.24"])

    rows = _rows(run, ledger, as_of, repo_root / "controls")

    found = [row for row in rows if row[0] == "dora:Art.24"]
    assert found == ([["dora:Art.24", "No Evidence"]] if seconds_after else [])


@pytest.mark.p2
def test_a_framework_added_after_the_records_has_no_evidence(run, repo_root, merged, tmp_path, as_of):  # noqa: F811
    controls = tmp_path / "controls"
    shutil.copytree(repo_root / "controls", controls)
    shutil.copy(repo_root / "tests/fixtures/controls/fixture-framework.yaml", controls)

    rows = _rows(run, merged, as_of, controls)

    assert [row for row in rows if row[0].startswith("fixture-framework:")] == [
        ["fixture-framework:DISCOVERY-1", "No Evidence"],
        ["fixture-framework:EXPERIMENT-1", "No Evidence"],
    ]


@pytest.mark.p2
def test_an_empty_ledger_leaves_every_allowlisted_control_without_evidence(run, repo_root, tmp_path, as_of):  # noqa: F811
    ledger = tmp_path / "ledger"
    ledger.mkdir()

    rows = _rows(run, ledger, as_of, repo_root / "controls")

    assert rows == [[control, "No Evidence"] for control in _allowlisted(repo_root / "controls")]


@pytest.mark.p2
def test_the_stamp_decides_without_a_link_and_an_unknown_stamp_gives_no_row(run, repo_root, tmp_path, as_of):  # noqa: F811
    controls = tmp_path / "controls"
    controls.mkdir()
    # A repeated id gives one row.
    (controls / "fw.yaml").write_text(
        "framework_id: fw\nallowlist: [fw:STAMPED, fw:OTHER, fw:OTHER]\nlinks: []\n", encoding="utf-8"
    )
    ledger = tmp_path / "ledger"
    _record(repo_root, ledger, "one", controls=["fw:STAMPED", "fw:UNKNOWN"])

    rows = _rows(run, ledger, as_of, controls)

    assert rows == [["fw:OTHER", "No Evidence"]]


@pytest.mark.p2
@pytest.mark.parametrize("content", [None, "framework_id: [", "framework_id: fw\n"])
def test_an_unusable_control_map_is_named(run, tmp_path, content):  # noqa: F811
    controls = tmp_path / "controls"
    named = controls
    if content is not None:
        controls.mkdir()
        named = controls / "bad.yaml"
        named.write_text(content, encoding="utf-8")

    code, out, err = run(QUERY, "--controls", str(controls))

    assert (code, out) == (1, "")
    assert str(named) in err
    assert "Traceback" not in err
