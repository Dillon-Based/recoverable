"""`recoverable sql latest-experiment-per-component` against `parse_record` on the same files (AD-3)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.cli.main import main

pytestmark = [pytest.mark.p2, pytest.mark.covers("12.1:verify")]

QUERY = "latest-experiment-per-component"
HEADER = ["target_component", "record_id", "recorded_at", "fault_type", "aborted"]
FIXTURES = "tests/fixtures/ledgers"
CASES = [
    "records-30-days-old",
    "records-120-days-old",
    "framework-without-records",
    "one-failed-result",
    "two-failed-results",
    "full-coverage-one-failed",
    "one-aborted-result",
]


@pytest.fixture
def run(repo_root, monkeypatch, capsys):
    """Run `recoverable sql ...` from the repo root; return the exit code, stdout and stderr."""
    monkeypatch.chdir(repo_root)

    def invoke(*args: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["recoverable", "sql", *args])
        try:
            main()
            code = 0
        except SystemExit as exc:
            code = exc.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return invoke


@pytest.fixture
def merged(repo_root, tmp_path) -> Path:
    """Every fixture ledger in one root."""
    root = tmp_path / "merged"
    for case in CASES:
        shutil.copytree(repo_root / FIXTURES / case, root, dirs_exist_ok=True)
    return root


def _table(stdout: str) -> list[list[str]]:
    return [line.split() for line in stdout.splitlines()]


def _expected(ledger: Path, as_of: datetime) -> list[list[str]]:
    """The table's rows, worked out from the ledger's owners instead of SQL."""
    latest = {}
    for record in load_records(ledger):
        if record.kind != "experiment" or record.recorded_at > as_of:
            continue
        known = latest.get(record.body.target_component)
        if known is None or (record.recorded_at, record.record_id) > (known.recorded_at, known.record_id):
            latest[record.body.target_component] = record
    return [
        [
            component,
            record.record_id,
            record.recorded_at.isoformat().replace("+00:00", "Z"),
            record.body.fault_type,
            "true" if record.body.aborted else "false",
        ]
        for component, record in sorted(latest.items())
    ]


def _hashes(ledger: Path) -> dict[str, str]:
    return {
        path.relative_to(ledger).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in ledger.rglob("*")
        if path.is_file()
    }


def _record(repo_root: Path, ledger: Path, name: str, **changes: object) -> None:
    """Write a copy of a fixture Experiment Record with `changes` to its envelope or body."""
    source = next((repo_root / FIXTURES / "one-failed-result").rglob("*-experiment-*.jsonl"))
    record = json.loads(source.read_text(encoding="utf-8"))
    for key, value in changes.items():
        (record if key in record else record["body"])[key] = value
    ledger.mkdir(parents=True, exist_ok=True)
    (ledger / f"{name}.jsonl").write_text(json.dumps(record, indent=2), encoding="utf-8")


@pytest.mark.parametrize("case", CASES)
def test_rows_equal_the_latest_record_per_component(run, repo_root, as_of, case):
    ledger = repo_root / FIXTURES / case
    before = _hashes(ledger)

    code, out, err = run(QUERY, "--ledger", str(ledger), "--as-of", as_of.strftime("%Y-%m-%dT%H:%M:%SZ"))

    assert (code, err) == (0, "")
    assert _table(out) == [HEADER, *_expected(ledger, as_of)]
    assert _hashes(ledger) == before


def test_all_fixture_ledgers_merged_give_one_row_per_component(run, merged, as_of):
    before = _hashes(merged)

    code, out, _ = run(QUERY, "--ledger", str(merged), "--as-of", as_of.strftime("%Y-%m-%dT%H:%M:%SZ"))

    assert code == 0
    rows = _table(out)[1:]
    assert rows == _expected(merged, as_of)
    assert len(rows) == len({row[0] for row in rows}) == 6
    assert _hashes(merged) == before


def test_the_committed_ledger_is_answered_from_the_repo_root(run, repo_root):
    ledger = repo_root / "evidence/ledger"
    before = _hashes(ledger)
    records = load_records(ledger)
    newest = max(record.recorded_at for record in records)

    code, out, err = run(QUERY, "--as-of", newest.isoformat().replace("+00:00", "Z"))

    assert (code, err) == (0, "")
    assert _table(out) == [HEADER, *_expected(ledger, newest)]
    targets = {record.body.target_component for record in records if record.kind == "experiment"}
    assert {row[0] for row in _table(out)[1:]} == targets
    assert _hashes(ledger) == before


@pytest.mark.parametrize("seconds_before", [0, 1])
def test_as_of_cuts_off_later_records_and_counts_one_at_that_instant(run, merged, seconds_before):
    newer = datetime.fromisoformat("2026-11-07T12:00:00Z")
    as_of = newer - timedelta(seconds=seconds_before)

    code, out, _ = run(QUERY, "--ledger", str(merged), "--as-of", as_of.strftime("%Y-%m-%dT%H:%M:%SZ"))

    assert code == 0
    assert _table(out) == [HEADER, *_expected(merged, as_of)]
    [row] = _table(out)[1:]
    assert row[2] == ("2026-08-09T12:00:00Z" if seconds_before else "2026-11-07T12:00:00Z")


def test_without_as_of_the_cut_off_is_now(run, repo_root, tmp_path):
    ledger = tmp_path / "ledger"
    _record(repo_root, ledger, "past", record_id="01M95KKAG0F1XT0RE000000001", recorded_at="2000-01-01T00:00:00Z")
    _record(repo_root, ledger, "future", record_id="01M95KKAG0F1XT0RE000000002", recorded_at="2999-01-01T00:00:00Z")

    code, out, _ = run(QUERY, "--ledger", str(ledger))

    assert code == 0
    assert [row[1] for row in _table(out)[1:]] == ["01M95KKAG0F1XT0RE000000001"]


def test_a_folder_name_with_glob_characters_reads_that_folder(run, repo_root, tmp_path):
    ledger = tmp_path / "it's [1]*?"
    _record(repo_root, ledger, "mine", record_id="01M95KKAG0F1XT0RE000000001")
    # What the unescaped name would match instead.
    _record(repo_root, tmp_path / "it's 1", "other", record_id="01M95KKAG0F1XT0RE000000002")

    code, out, err = run(QUERY, "--ledger", str(ledger), "--as-of", "2026-12-07T12:00:00Z")

    assert (code, err) == (0, "")
    assert [row[1] for row in _table(out)[1:]] == ["01M95KKAG0F1XT0RE000000001"]


@pytest.mark.parametrize("case", [None, "framework-without-records"])
def test_a_ledger_without_experiment_records_gives_the_header_only(run, repo_root, tmp_path, case):
    ledger = tmp_path if case is None else repo_root / FIXTURES / case

    code, out, err = run(QUERY, "--ledger", str(ledger))

    assert (code, err) == (0, "")
    assert _table(out) == [HEADER]


@pytest.mark.parametrize("name", ["nope", f"../queries/{QUERY}", f"sql/queries/{QUERY}.sql"])
def test_an_unknown_query_is_named_beside_the_known_ones(run, name):
    code, out, err = run(name)

    assert (code, out) == (1, "")
    assert repr(name) in err
    assert "known queries: " in err and QUERY in err.split("known queries: ")[1]


@pytest.mark.parametrize(
    "content",
    [
        b"not JSON",
        b"",
        b"\xff\xfe",
        b"[1, 2]",
        b"{}{}",
        b'{"kind": "experiment", "recorded_at": "2026-12-06T12:00:00Z"}',
        b'{"record_id": "A", "recorded_at": "2026-12-06T12:00:00Z"}',
        b'{"record_id": "A", "kind": "experiment"}',
        b'{"record_id": "A", "kind": "experiment", "recorded_at": "yesterday"}',
        b'{"record_id": "A", "kind": "experiment", "recorded_at": "2026-12-06T12:00:00Z", "body": {"aborted": "maybe"}}',
    ],
)
def test_a_file_that_is_not_a_record_makes_the_ledger_unusable(run, repo_root, tmp_path, content):
    ledger = tmp_path / "ledger"
    _record(repo_root, ledger, "good")
    (ledger / "bad.jsonl").write_bytes(content)

    code, out, err = run(QUERY, "--ledger", str(ledger))

    assert (code, out) == (1, "")
    assert str(ledger) in err
    assert "Traceback" not in err


def test_an_empty_file_does_not_hide_a_file_holding_two_records(run, repo_root, tmp_path):
    ledger = tmp_path / "ledger"
    _record(repo_root, ledger, "two")
    (ledger / "two.jsonl").write_bytes((ledger / "two.jsonl").read_bytes() * 2)
    (ledger / "empty.jsonl").write_bytes(b"")

    code, out, err = run(QUERY, "--ledger", str(ledger))

    assert (code, out) == (1, "")
    assert str(ledger) in err


@pytest.mark.parametrize("name", ["missing", "a-file"])
def test_a_ledger_that_is_not_a_folder_is_named(run, tmp_path, name):
    (tmp_path / "a-file").write_text("{}", encoding="utf-8")

    code, out, err = run(QUERY, "--ledger", str(tmp_path / name))

    assert (code, out) == (1, "")
    assert str(tmp_path / name) in err
    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("value", ["yesterday", "2026-12-07T12:00:00+01:00", "1765108800"])
def test_an_as_of_that_is_not_utc_rfc_3339_is_a_usage_error(run, value):
    code, out, err = run(QUERY, "--as-of", value)

    assert (code, out) == (2, "")
    assert "is not a UTC RFC 3339 timestamp with Z" in err
