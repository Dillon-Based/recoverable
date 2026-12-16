"""The GitHub lookups and blob ids `recoverable forecast` uses."""

from __future__ import annotations

import subprocess

import pytest

from recoverable.adapters.git_blobs import blob_id, input_versions
from recoverable.adapters.github import (
    GithubError,
    PullRequest,
    first_parent,
    list_completed_runs,
    merged_pull_request,
    pull_request_commits,
    pull_request_numbers,
)
from tests.support.github_replay import Replay

pytestmark = [pytest.mark.p1, pytest.mark.covers("15.2:verify")]

API = "http://api"
SHA = "a1" * 20
REPO = "/repos/octo/demo"
PULLS = f"{REPO}/commits/{SHA}/pulls?per_page=100"
RUNS = f"{REPO}/actions/workflows/resilience-check.yml/runs?status=completed"


def _replay(**routes: list[str]) -> Replay:
    return Replay(API, {("GET", target): names for target, names in routes.items()})


def test_the_pull_request_is_the_merged_one_whose_merge_commit_is_the_sha():
    replay = _replay(**{PULLS: ["pulls-merge"]})
    assert merged_pull_request("octo/demo", SHA, "t", API, replay.urlopen) == PullRequest(7, "feature")


@pytest.mark.parametrize("fixture", ["list-empty", "pulls-other-merge", "pulls-unmerged"])
def test_no_pull_request_when_none_merged_at_the_sha(fixture):
    replay = _replay(**{PULLS: [fixture]})
    assert merged_pull_request("octo/demo", SHA, "t", API, replay.urlopen) is None


def test_pull_request_numbers_and_first_parent():
    replay = _replay(**{PULLS: ["pulls-other-merge"], f"{REPO}/commits/{SHA}": ["commit-merge"]})
    assert pull_request_numbers("octo/demo", SHA, "t", API, replay.urlopen) == (7,)
    assert first_parent("octo/demo", SHA, "t", API, replay.urlopen) == "b2" * 20


def test_a_commit_without_a_parent_is_an_error():
    replay = _replay(**{f"{REPO}/commits/{SHA}": ["commit-no-parent"]})
    with pytest.raises(GithubError, match="no parent"):
        first_parent("octo/demo", SHA, "t", API, replay.urlopen)


def test_runs_of_a_merged_pull_request_are_found_by_its_commits():
    """The API empties a run's `pull_requests` once the pull request merges, so the head commit decides."""
    replay = _replay(
        **{
            f"{REPO}/pulls/7/commits?per_page=100": ["pull-commits"],
            f"{RUNS}&branch=feature&per_page=100": ["runs-for-pull-request"],
        }
    )
    commits = pull_request_commits("octo/demo", 7, "t", API, replay.urlopen)
    runs = list_completed_runs(
        "octo/demo", "resilience-check.yml", None, "t", API, replay.urlopen, branch="feature", head_shas=commits
    )
    assert [(r.id, r.head_sha) for r in runs] == [(1, "11" * 20), (2, "22" * 20), (3, "33" * 20)]


def test_runs_of_the_day_have_no_head_sha_when_the_api_omits_it():
    import datetime

    replay = _replay(**{f"{RUNS}&created=2026-12-10&per_page=100": ["runs-page-two"]})
    runs = list_completed_runs(
        "octo/demo", "resilience-check.yml", datetime.date(2026, 12, 10), "t", API, replay.urlopen
    )
    assert runs and all(r.head_sha is None for r in runs)


def test_blob_ids_are_those_git_gives(tmp_path):
    data = b"hello\nworld\n"
    path = tmp_path / "f"
    path.write_bytes(data)
    git = subprocess.run(["git", "hash-object", str(path)], capture_output=True, text=True, check=True)
    assert blob_id(data) == git.stdout.strip()
    assert blob_id(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def test_input_versions_has_one_entry_per_file_keyed_by_path_and_skips_absent_paths(tmp_path):
    (tmp_path / "ledger/2026").mkdir(parents=True)
    (tmp_path / "ledger/2026/a.jsonl").write_bytes(b"a\n")
    (tmp_path / "ledger/b.jsonl").write_bytes(b"b\n")
    (tmp_path / "services.yaml").write_bytes(b"s\n")
    versions = input_versions(tmp_path, ["ledger", "services.yaml", "cost-model.yaml"])
    assert versions == {
        "ledger/2026/a.jsonl": blob_id(b"a\n"),
        "ledger/b.jsonl": blob_id(b"b\n"),
        "services.yaml": blob_id(b"s\n"),
    }
