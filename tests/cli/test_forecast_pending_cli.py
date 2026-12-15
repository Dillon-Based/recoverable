"""`recoverable forecast pending`, and the duplicate test `forecast` makes before it writes (AD-13)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.cli.test_forecast_cli import MERGE, ROOT, _forecast, _repo, _routes, base, scratch_checkout
from tests.support.git_repo import commit_all, git, write
from tests.support.github_replay import Replay, recorded

__all__ = ["base"]  # the module-scoped base checkout fixture, shared with the `forecast` tests

WORKFLOW = ".github/workflows/forecast.yml"
FIXTURE_LEDGER = ROOT / "tests/fixtures/ledgers/one-forecast"

pytestmark = [pytest.mark.p0, pytest.mark.covers("15.3:verify")]


class Merges(Replay):
    """Answers each commit's pulls: the recorded merged pull request for a SHA in `merged`, else none."""

    def __init__(self, merged: set[str], answers: dict[str, str] | None = None) -> None:
        super().__init__("", {})
        self.merged = merged
        self.answers = answers or {}

    def answer(self, method: str, target: str, payload: dict | None, token: str | None) -> dict:
        self.requests.append((method, target, payload))
        sha = target.split("/commits/")[1].split("/")[0]
        if sha in self.answers:
            return recorded(self.answers[sha], self.api)
        if sha not in self.merged:
            return recorded("list-empty", self.api)
        exchange = recorded("pulls-merge", self.api)
        exchange["body"][0]["merge_commit_sha"] = sha
        return exchange

    def asked(self) -> list[str]:
        return [target.split("/commits/")[1].split("/")[0] for _, target, _ in self.requests]


def _pending(checkout: Path, replay: Replay, *, token: str | None = "tok", repo: str | None = "octo/demo"):
    server, api = replay.serve()
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_API_URL", "GITHUB_REPOSITORY")}
    env["GITHUB_API_URL"] = api
    if token:
        env["GITHUB_TOKEN"] = token
    argv = ["forecast", "pending", "--checkout", str(checkout), *(("--repo", repo) if repo else ())]
    try:
        return subprocess.run(
            [sys.executable, "-c", "from recoverable.cli.main import main; main()", *argv],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=env,
        )
    finally:
        server.shutdown()


def _commit(checkout: Path, name: str) -> str:
    write(checkout, name, name)
    return commit_all(checkout, name)


def _merge(checkout: Path, branch: str, *files: str) -> tuple[str, list[str]]:
    """Merge a new branch holding one commit per file with a merge commit; return it and the branch's commits."""
    git(checkout, "switch", "--quiet", "-c", branch)
    side = [_commit(checkout, name) for name in files]
    git(checkout, "switch", "--quiet", "main")
    git(checkout, "merge", "--quiet", "--no-ff", "-m", f"merge {branch}", branch)
    return git(checkout, "rev-parse", "HEAD"), side


def _push(checkout: Path) -> None:
    git(checkout, "push", "--quiet", "origin", "main")


def _add_record(checkout: Path, merge_commit: str, *, name: str | None = None, ulid_end: str = "0") -> None:
    """Commit and push a `forecast` record for `merge_commit`, made from the fixture ledger's one."""
    (source,) = FIXTURE_LEDGER.rglob("*-forecast-*.jsonl")
    record = json.loads(source.read_text(encoding="utf-8"))
    record["body"]["merge_commit"] = merge_commit
    record["record_id"] = record["record_id"][:-1] + ulid_end
    write(checkout, f"evidence/ledger/2026/{name or f'{merge_commit}-{ulid_end}'}.jsonl", json.dumps(record))
    commit_all(checkout, "record")
    _push(checkout)


class History:
    """`main` with a merge older than the forecast workflow, then each kind of commit after it."""

    def __init__(self, parent: Path) -> None:
        self.checkout = scratch_checkout(parent)
        self.old, _ = _merge(self.checkout, "old", "old.txt")
        self.added = _commit(self.checkout, WORKFLOW)
        self.squash = _commit(self.checkout, "squashed.txt")
        self.direct = _commit(self.checkout, "direct.txt")
        git(self.checkout, "switch", "--quiet", "-c", "unmerged")
        self.unmerged = _commit(self.checkout, "unmerged.txt")
        git(self.checkout, "switch", "--quiet", "main")
        self.merge, self.side = _merge(self.checkout, "feature", "one.txt", "two.txt")
        _push(self.checkout)
        # The API knows a pull request merge for every one of these, so only the walk can leave one out.
        self.merged = {self.old, self.squash, self.merge, *self.side}

    def replay(self) -> Merges:
        return Merges(self.merged, {self.unmerged: "pulls-unmerged"})


@pytest.fixture
def history(tmp_path) -> History:
    return History(tmp_path / "git")


@pytest.mark.covers("15.3:AC-1")
def test_the_squash_and_merge_commits_since_the_workflow_are_listed_oldest_first(history):
    replay = history.replay()
    done = _pending(history.checkout, replay)
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{history.squash}\n{history.merge}\n"
    assert done.stderr == ""
    # The adding commit is the last one walked; older commits and second parents are never looked up.
    assert replay.asked() == [history.added, history.squash, history.direct, history.merge]


def test_the_commit_that_added_the_workflow_is_walked_even_when_it_is_a_merge(tmp_path):
    checkout = scratch_checkout(tmp_path / "git")
    added, _ = _merge(checkout, "workflow", WORKFLOW)
    _push(checkout)
    done = _pending(checkout, Merges({added}))
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{added}\n"


def test_removing_and_adding_the_workflow_again_keeps_the_first_addition(history):
    git(history.checkout, "rm", "--quiet", WORKFLOW)
    commit_all(history.checkout, "remove")
    _commit(history.checkout, WORKFLOW)
    _push(history.checkout)
    done = _pending(history.checkout, history.replay())
    assert done.stdout == f"{history.squash}\n{history.merge}\n", done.stderr


@pytest.mark.covers("15.3:AC-2")
def test_a_recorded_merge_is_left_out_without_asking_the_api(history):
    _add_record(history.checkout, history.squash)
    replay = history.replay()
    done = _pending(history.checkout, replay)
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{history.merge}\n"
    assert history.squash not in replay.asked()


@pytest.mark.covers("15.3:AC-2")
def test_once_every_listed_merge_is_recorded_a_second_run_prints_nothing(history):
    listed = _pending(history.checkout, history.replay()).stdout.split()
    assert listed
    for sha in listed:
        _add_record(history.checkout, sha)
    done = _pending(history.checkout, history.replay())
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""


@pytest.mark.covers("15.3:AC-4")
def test_two_records_for_one_merge_still_count_as_recorded(history):
    _add_record(history.checkout, history.squash, ulid_end="0")
    _add_record(history.checkout, history.squash, ulid_end="1")
    done = _pending(history.checkout, history.replay())
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{history.merge}\n"


def test_only_what_is_committed_on_origin_main_counts_not_file_names_or_the_working_tree(history):
    # Named after the squash commit, but recording the merge commit.
    _add_record(history.checkout, history.merge, name=history.squash)
    # A record for the squash commit, committed locally and never pushed.
    (source,) = FIXTURE_LEDGER.rglob("*-forecast-*.jsonl")
    record = json.loads(source.read_text(encoding="utf-8"))
    record["body"]["merge_commit"] = history.squash
    write(history.checkout, "evidence/ledger/2026/local.jsonl", json.dumps(record))
    commit_all(history.checkout, "unpushed")
    write(history.checkout, "evidence/ledger/2026/broken.jsonl", "not a record")
    done = _pending(history.checkout, history.replay())
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{history.squash}\n"


def _shallow(history: History, tmp_path: Path) -> Path:
    origin = git(history.checkout, "remote", "get-url", "origin")
    git(history.checkout, "clone", "--quiet", "--depth=1", f"file://{origin}", str(tmp_path / "shallow"))
    return tmp_path / "shallow"


def _no_origin_main(history: History, tmp_path: Path) -> Path:
    git(history.checkout, "update-ref", "-d", "refs/remotes/origin/main")
    return history.checkout


def _never_added(history: History, tmp_path: Path) -> Path:
    return scratch_checkout(tmp_path / "bare-of-workflow")


def _unreadable_record(history: History, tmp_path: Path) -> Path:
    write(history.checkout, "evidence/ledger/2026/broken.jsonl", "not a record")
    commit_all(history.checkout, "broken")
    _push(history.checkout)
    return history.checkout


def _not_a_repository(history: History, tmp_path: Path) -> Path:
    shutil.rmtree(history.checkout / ".git")
    return history.checkout


@pytest.mark.parametrize(
    ("spoil", "says"),
    [
        (_shallow, "shallow clone"),
        (_no_origin_main, "no origin/main"),
        (_never_added, f"added {WORKFLOW}"),
        (_unreadable_record, "origin/main:evidence/ledger/2026/broken.jsonl"),
        (_not_a_repository, "git rev-parse failed"),
    ],
    ids=["shallow", "no-origin-main", "never-added", "unreadable-record", "not-a-repository"],
)
def test_an_unusable_history_exits_1_naming_the_cause_and_lists_nothing(history, tmp_path, spoil, says):
    checkout = spoil(history, tmp_path)
    done = _pending(checkout, history.replay())
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert done.stdout == ""


@pytest.mark.parametrize(
    ("kwargs", "says"),
    [({"token": None}, "GITHUB_TOKEN is not set"), ({"repo": None}, "--repo")],
    ids=["no-token", "no-repository"],
)
def test_a_missing_token_or_repository_exits_1_and_lists_nothing(history, kwargs, says):
    replay = history.replay()
    done = _pending(history.checkout, replay, **kwargs)
    assert done.returncode == 1 and says in done.stderr
    assert done.stdout == "" and replay.requests == []


def test_an_api_failure_after_a_listed_merge_prints_no_partial_list(history):
    replay = Merges(history.merged, {history.merge: "forbidden"})
    done = _pending(history.checkout, replay)
    assert done.returncode == 1 and "could not read octo/demo from the API" in done.stderr
    assert history.squash in replay.asked() and done.stdout == ""


@pytest.mark.covers("15.3:AC-3")
def test_a_record_pushed_since_the_last_fetch_stops_forecast_writing(tmp_path, base):
    checkout = scratch_checkout(tmp_path / "git")
    other = tmp_path / "other"
    git(checkout, "clone", "--quiet", git(checkout, "remote", "get-url", "origin"), str(other))
    _add_record(other, MERGE)
    stale = git(checkout, "rev-parse", "origin/main")
    done, ledger, _ = _forecast(tmp_path, base, _routes(), extra=_repo(), checkout=checkout)
    assert done.returncode == 0, done.stderr
    assert "already has a Change Forecast Record" in done.stdout
    assert not ledger.exists()
    assert git(checkout, "rev-parse", "origin/main") != stale


def test_a_record_for_another_merge_does_not_stop_forecast_writing(tmp_path, base):
    checkout = scratch_checkout(tmp_path / "git")
    _add_record(checkout, "f0" * 20)
    done, ledger, _ = _forecast(tmp_path, base, _routes(), extra=_repo(), checkout=checkout)
    assert done.returncode == 0, done.stderr
    assert len(list(ledger.rglob("*.jsonl"))) == 1


@pytest.mark.parametrize("remote", ["unreachable", "absent", "shallow", "unreadable-record"])
def test_forecast_writes_nothing_when_it_cannot_tell_whether_the_merge_is_recorded(tmp_path, base, remote):
    checkout = scratch_checkout(tmp_path / "git")
    says = "git fetch failed"
    if remote == "unreachable":
        git(checkout, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    elif remote == "absent":
        git(checkout, "remote", "remove", "origin")
    elif remote == "shallow":
        _commit(checkout, "more.txt")
        _push(checkout)
        origin = git(checkout, "remote", "get-url", "origin")
        git(checkout, "clone", "--quiet", "--depth=1", f"file://{origin}", str(tmp_path / "shallow"))
        checkout, says = tmp_path / "shallow", "shallow clone"
    else:
        write(checkout, "evidence/ledger/2026/broken.jsonl", "not a record")
        commit_all(checkout, "broken")
        _push(checkout)
        says = "origin/main:evidence/ledger/2026/broken.jsonl"
    done, ledger, _ = _forecast(tmp_path, base, _routes(), extra=_repo(), checkout=checkout)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert "nothing was written" in done.stderr
    assert not ledger.exists()


def test_without_the_action_the_record_flags_are_still_required(tmp_path):
    done = subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "forecast"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2
    for flag in ("--merge-commit", "--base-plan", "--head-plan", "--as-of"):
        assert flag in done.stderr
