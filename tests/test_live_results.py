"""`--live-results` records what live tests observed in the trace workflow's format (schema 0.1.0)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import live_results
from tests.support.git_repo import git, init_repo, write
from tests.support.live_results import Outcome, merge, status_for, target_for

pytestmark = pytest.mark.p1

SHA = "a" * 40
NEWER = "b" * 40
IAM = "recoverable--e1-s5--AC-2"
TRACE = "recoverable--e1-s9--AC-1"


def outcome(nodeid="tests/t.py::test_a", requirement=IAM, status="pass", detail="passed in 1.0 s") -> Outcome:
    return Outcome(nodeid, requirement, status, detail, "2026-12-11T16:00:00Z")


def document(*outcomes: Outcome, existing=None, sha=SHA) -> dict:
    return merge(existing, outcomes, source_sha=sha, producer="test", observed_at="2026-12-11T16:00:00Z")


@pytest.mark.parametrize(
    ("when", "outcome_", "expected"),
    [
        ("call", "passed", "pass"), ("call", "failed", "fail"), ("call", "skipped", "skipped"),
        ("setup", "failed", "blocked"), ("setup", "skipped", "skipped"),
        ("setup", "passed", None), ("teardown", "passed", None), ("teardown", "failed", None),
    ],
)
def test_status_of_each_report(when: str, outcome_: str, expected: str | None) -> None:
    assert status_for(when, outcome_) == expected


def test_targets_are_story_numbers() -> None:
    assert target_for(IAM) == "1.5" and target_for("recoverable--e5-s6--verify") == "5.6"
    assert target_for("AC-1") == "AC-1"


def test_a_result_has_the_fields_trace_counts() -> None:
    [result] = document(outcome())["results"]

    assert result == {
        "id": "1.5-LIVE-001", "requirement_id": IAM, "title": "test_a", "status": "pass",
        "evidence": "`tests/t.py::test_a` passed in 1.0 s", "observed_at": "2026-12-11T16:00:00Z", "source_sha": SHA,
    }
    assert result["status"] in live_results.STATUSES


def test_ids_are_unique_and_numbered_per_story() -> None:
    results = document(
        outcome("tests/t.py::test_a", IAM), outcome("tests/t.py::test_b", IAM),
        outcome("tests/u.py::test_c", TRACE),
    )["results"]

    assert [r["id"] for r in results] == ["1.5-LIVE-001", "1.5-LIVE-002", "1.9-LIVE-001"]
    assert len({r["id"] for r in results}) == len(results)


def test_one_test_covering_two_criteria_gives_two_results() -> None:
    results = document(outcome(requirement=IAM), outcome(requirement=TRACE))["results"]

    assert sorted(r["requirement_id"] for r in results) == [IAM, TRACE]


def test_a_partial_run_keeps_the_other_tests_and_replaces_its_own() -> None:
    first = document(outcome("tests/t.py::test_a", IAM, "fail", "failed in 2.0 s"), outcome("tests/u.py::test_c", TRACE))

    second = document(outcome("tests/t.py::test_a", IAM, "pass"), existing=first, sha=NEWER)

    by_requirement = {r["requirement_id"]: r for r in second["results"]}
    assert by_requirement[IAM]["status"] == "pass" and by_requirement[IAM]["source_sha"] == NEWER
    # The test this run skipped keeps its own commit, so trace can call it stale once the code moves on.
    assert by_requirement[TRACE]["source_sha"] == SHA
    assert len(second["results"]) == 2 and second["source_sha"] == NEWER


def test_a_rerun_does_not_duplicate_results() -> None:
    once = document(outcome())

    assert document(outcome(), existing=once)["results"] == once["results"]


def test_an_unreadable_or_foreign_file_is_not_extended(tmp_path: Path) -> None:
    for name, content in (("missing.json", None), ("garbage.json", "{"), ("other.json", '{"schema_version": "1.0.0", "results": []}')):
        path = tmp_path / name
        if content is not None:
            path.write_text(content)
        assert live_results.load(path) is None


def test_write_creates_parent_directories_and_leaves_no_scratch_file(tmp_path: Path) -> None:
    path = tmp_path / "a/b/results.json"

    live_results.write(path, document(outcome()))

    assert json.loads(path.read_text())["schema_version"] == "0.1.0"
    assert [p.name for p in path.parent.iterdir()] == ["results.json"]


SAMPLE = '''
import pytest

@pytest.mark.covers("recoverable--e1-s5--AC-2", "recoverable--e9-s1--AC-1")
def test_passes():
    pass

@pytest.mark.covers("recoverable--e1-s9--AC-1")
def test_fails():
    assert False, "edge missing"

@pytest.fixture
def estate():
    raise RuntimeError("no estate")

@pytest.mark.covers("recoverable--e1-s8--AC-1")
def test_cannot_start(estate):
    pass

def test_uncovered():
    pass
'''


def _pytest(repo: Path, *args: str, live: bool = True) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "RECOVERABLE_LIVE"} | {"PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
    if live:
        env["RECOVERABLE_LIVE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.support.live_results_plugin", "-o", "addopts=", "-p", "no:cacheprovider", "-q", *args],
        cwd=repo, env=env, capture_output=True, text=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = init_repo(tmp_path / "repo")
    write(root, "test_sample.py", SAMPLE)
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "sample")
    return root


def test_end_to_end_a_run_writes_one_result_per_covered_criterion(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "results.json"

    run = _pytest(repo, "--live-results", str(out))

    assert "live results: 4 recorded" in run.stdout
    sha = git(repo, "rev-parse", "HEAD")
    results = json.loads(out.read_text())
    assert results["source_sha"] == sha and results["schema_version"] == "0.1.0"
    got = {(r["requirement_id"], r["status"]) for r in results["results"]}
    assert got == {
        ("recoverable--e1-s5--AC-2", "pass"), ("recoverable--e9-s1--AC-1", "pass"),
        ("recoverable--e1-s9--AC-1", "fail"), ("recoverable--e1-s8--AC-1", "blocked"),
    }
    failed = next(r for r in results["results"] if r["status"] == "fail")
    assert "edge missing" in failed["evidence"] and failed["source_sha"] == sha
    assert all(r["source_sha"] == sha for r in results["results"])


def test_end_to_end_without_the_option_or_without_live_nothing_is_written(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "results.json"

    _pytest(repo)
    _pytest(repo, "--live-results", str(out), live=False)

    assert not out.exists()


def test_end_to_end_a_uncommitted_change_is_noted_and_a_non_repo_is_refused(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "results.json"
    write(repo, "test_sample.py", SAMPLE + "\n# changed\n")

    _pytest(repo, "--live-results", str(out))
    assert "uncommitted" in json.loads(out.read_text())["producer"]

    bare = tmp_path / "plain"
    bare.mkdir()
    (bare / "test_sample.py").write_text(SAMPLE)
    run = _pytest(bare, "--live-results", str(tmp_path / "none.json"))
    assert "needs a git commit" in run.stdout + run.stderr and not (tmp_path / "none.json").exists()
