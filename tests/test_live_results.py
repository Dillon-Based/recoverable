"""`make test-live` records live outcomes per covered criterion (tests/support/live_results.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from recoverable.adapters import live_results as lr
from tests.support.git_repo import commit_all, init_repo, write
from tests.support.live_results import source_sha, status_of

pytestmark = pytest.mark.p2

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = "tests/fixture_sources/live_results/sample_live.py"


def test_covers_id_becomes_the_trace_criterion_id():
    assert lr.requirement_id("1.5:AC-2") == "recoverable--e1-s5--AC-2"
    assert lr.requirement_id("10.4:verify") == "recoverable--e10-s4--verify"
    with pytest.raises(ValueError, match="not a covers id"):
        lr.requirement_id("1.5-AC-2")


@pytest.mark.parametrize(
    ("phases", "status"),
    [
        ({"setup": "passed", "call": "passed", "teardown": "passed"}, "pass"),
        ({"setup": "passed", "call": "failed", "teardown": "passed"}, "fail"),
        ({"setup": "passed", "call": "passed", "teardown": "failed"}, "fail"),
        ({"setup": "failed", "teardown": "passed"}, "blocked"),
        ({"setup": "skipped"}, "skipped"),
        ({"setup": "passed", "call": "skipped", "teardown": "passed"}, "skipped"),
    ],
)
def test_status_from_phase_outcomes(phases, status):
    assert status_of(phases) == status


def test_one_record_per_covered_criterion():
    records = lr.observed("t.py::test_x", ["1.5:AC-2", "1.5:AC-3"], "pass", "ok", "2026-12-11T00:00:00Z", "abc1234")
    assert [r["requirement_id"] for r in records] == ["recoverable--e1-s5--AC-2", "recoverable--e1-s5--AC-3"]
    assert {r["source_sha"] for r in records} == {"abc1234"}
    with pytest.raises(ValueError, match="unknown status 'passed'"):
        lr.observed("t.py::test_x", ["1.5:AC-2"], "passed", "", "", "")


def test_merge_replaces_the_same_test_and_criterion_and_keeps_the_rest():
    old = lr.merge(
        [],
        lr.observed("t.py::a", ["1.5:AC-2"], "fail", "x", "t0", "old")
        + lr.observed("t.py::b", ["1.2:AC-1"], "pass", "y", "t0", "old"),
    )
    new = lr.observed("t.py::a", ["1.5:AC-2"], "pass", "z", "t1", "new")
    merged = lr.merge(old, new)
    by_title = {r["title"]: r for r in merged}
    assert len(merged) == 2
    assert by_title["t.py::a"]["status"] == "pass" and by_title["t.py::a"]["source_sha"] == "new"
    assert by_title["t.py::b"]["source_sha"] == "old"
    assert sorted(r["id"] for r in merged) == ["1.2-LIVE-001", "1.5-LIVE-001"]
    assert lr.merge(merged, []) == merged


def test_load_ignores_a_missing_unreadable_or_foreign_file(tmp_path):
    assert lr.load(tmp_path / "absent.json") == []
    (tmp_path / "bad.json").write_text("{")
    assert lr.load(tmp_path / "bad.json") == []
    (tmp_path / "v1.json").write_text(
        json.dumps({"schema_version": "1.0.0", "results": [{"requirement_id": "r", "title": "t"}]})
    )
    assert lr.load(tmp_path / "v1.json") == []


def test_make_test_live_collects_when_results_file_already_exists(tmp_path):
    out = tmp_path / "live results.json"
    out.write_text("{}")

    run = subprocess.run(
        ["make", "test-live", f"LIVE_RESULTS={out}"],
        cwd=ROOT,
        env={**os.environ, "PYTEST_ADDOPTS": "--collect-only -q -p no:cacheprovider"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert run.returncode == 0, run.stdout + run.stderr
    assert out.read_text() == "{}"


def _run_sample(out: Path, *args: str, live: bool = True) -> subprocess.CompletedProcess:
    env = {**os.environ, "RECOVERABLE_LIVE": "1" if live else "0"}
    command = [
        sys.executable,
        "-m",
        "pytest",
        SAMPLE,
        "-m",
        "live",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:xdist",
        "-q",
    ]
    command.append(f"--live-results={out}")
    return subprocess.run(command + list(args), cwd=ROOT, env=env, capture_output=True, text=True, check=False)


def test_a_live_run_writes_every_outcome_against_its_criteria(tmp_path):
    out = tmp_path / "live.json"
    run = _run_sample(out)
    assert run.returncode == 1, run.stdout  # the sample has a failing and an erroring test
    data = json.loads(out.read_text())
    assert data["schema_version"] == "0.1.0"
    assert data["producer"].startswith(lr.PRODUCER)
    assert ("uncommitted changes" in data["producer"]) == (data["source_sha"] == "")
    status = {r["requirement_id"]: r["status"] for r in data["results"]}
    assert status == {
        "recoverable--e9-s1--AC-1": "pass",
        "recoverable--e9-s1--AC-2": "fail",
        "recoverable--e9-s2--verify": "fail",
        "recoverable--e9-s1--AC-3": "blocked",
        "recoverable--e9-s1--AC-4": "skipped",
    }
    by_req = {r["requirement_id"]: r for r in data["results"]}
    assert "observed 1" in by_req["recoverable--e9-s1--AC-2"]["evidence"]
    assert "no deployed estate" in by_req["recoverable--e9-s1--AC-3"]["evidence"]
    expected_sha, _ = source_sha(ROOT)
    assert data["source_sha"] == expected_sha
    assert {r["source_sha"] for r in data["results"]} == {data["source_sha"]}
    assert len({r["id"] for r in data["results"]}) == len(data["results"])
    assert "not recorded (no covers marker)" in run.stdout and "test_without_covers" in run.stdout


def test_a_clean_checkout_records_its_head(tmp_path):
    repo = init_repo(tmp_path / "repo")
    write(repo, "a.txt", "one")
    head = commit_all(repo)
    write(repo, "untracked.txt", "not part of the tree")

    assert source_sha(repo) == (head, False)


def test_a_dirty_checkout_records_no_sha(tmp_path):
    repo = init_repo(tmp_path / "repo")
    write(repo, "a.txt", "one")
    commit_all(repo)
    write(repo, "a.txt", "two")

    assert source_sha(repo) == ("", True)


def test_a_rerun_replaces_its_records_instead_of_appending(tmp_path):
    out = tmp_path / "live.json"
    _run_sample(out)
    first = json.loads(out.read_text())["results"]
    _run_sample(out)
    second = json.loads(out.read_text())["results"]
    assert [r["id"] for r in second] == [r["id"] for r in first]


def test_offline_or_uncovered_runs_leave_existing_results_untouched(tmp_path):
    out = tmp_path / "live.json"
    out.write_text("{}")
    offline = _run_sample(out, live=False)
    uncovered = _run_sample(out, "-k", "test_without_covers")

    assert offline.returncode == 0, offline.stdout
    assert uncovered.returncode == 0, uncovered.stdout
    assert out.read_text() == "{}"
    assert "test_without_covers" in uncovered.stdout


def test_a_partial_rerun_replaces_legacy_records_by_node_id(tmp_path):
    out = tmp_path / "live.json"
    first = {
        "requirement_id": "recoverable--e9-s1--AC-1",
        "title": "test_passes",
        "status": "fail",
        "evidence": "`tests/fixture_sources/live_results/sample_live.py::test_passes` failed in 1.0 s",
        "observed_at": "2026-12-11T00:00:00Z",
        "source_sha": "a" * 40,
    }
    second = {**first, "evidence": "`tests/another.py::test_passes` failed in 1.0 s"}
    out.write_text(json.dumps(lr.document([first, second], first["source_sha"], first["observed_at"])))

    run = _run_sample(out, "-k", "test_passes")

    assert run.returncode == 0, run.stdout
    kept, updated = json.loads(out.read_text())["results"]
    assert kept["evidence"] == second["evidence"]
    assert kept["source_sha"] == second["source_sha"]
    assert updated["title"] == f"{SAMPLE}::test_passes"
    assert updated["status"] == "pass"
    assert list(tmp_path.iterdir()) == [out]


def test_demo_outputs_do_not_make_the_checkout_dirty(tmp_path):
    repo = init_repo(tmp_path / "repo")
    outputs = ("state/graph.json", "state/observed.json", "runbooks/view-balance.md")
    for path in outputs:
        write(repo, path, "committed")
    head = commit_all(repo)
    for path in outputs:
        write(repo, path, "rewritten by make demo")
    write(repo, "evidence/ledger/2026/new.jsonl", "{}")

    assert source_sha(repo) == (head, False)


@pytest.mark.parametrize("edit", ["changed", "deleted"])
def test_rewriting_a_committed_ledger_record_records_no_sha(tmp_path, edit):
    repo = init_repo(tmp_path / "repo")
    record = write(repo, "evidence/ledger/2026/old.jsonl", "{}")
    commit_all(repo)
    if edit == "changed":
        record.write_text('{"edited":true}')
    else:
        record.unlink()

    assert source_sha(repo) == ("", True)
