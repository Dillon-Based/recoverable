"""`recoverable ledger-guard` and `recoverable schemas`: exit codes and messages (P0-002)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.git_repo import commit_all, git, init_repo, write

pytestmark = pytest.mark.p0

LEDGER = "evidence/ledger/2026/first.jsonl"


def _run(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", *args],
        cwd=cwd,
        env=os.environ | (env or {}),
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = init_repo(tmp_path / "repo")
    write(repo, LEDGER, "{}\n")
    commit_all(repo, "base")
    git(repo, "tag", "base")
    return repo


@pytest.mark.covers("2.4:AC-1")
def test_only_a_new_file_exits_0(repo):
    write(repo, "evidence/ledger/2026/second.jsonl", "{}\n")
    commit_all(repo)

    result = _run(repo, "ledger-guard", "--base", "base")

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("change", "reported"),
    [
        (lambda repo: write(repo, LEDGER, '{"a": 1}\n'), f"M\t{LEDGER}"),
        (lambda repo: git(repo, "mv", LEDGER, "evidence/ledger/2026/other.jsonl"), f"R100\t{LEDGER}"),
        (lambda repo: git(repo, "rm", "--quiet", LEDGER), f"D\t{LEDGER}"),
    ],
    ids=["modified-line", "renamed", "deleted"],
)
@pytest.mark.covers("2.4:AC-1")
def test_a_rewrite_exits_1_naming_status_and_path(repo, change, reported):
    change(repo)
    commit_all(repo)
    (repo / "docs").mkdir()

    for cwd in (repo, repo / "docs"):
        result = _run(cwd, "ledger-guard", "--base", "base")

        assert result.returncode == 1
        assert reported in result.stderr
        assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    ("base", "cause"),
    [("no-such-ref", "unknown base"), ("elsewhere", "not an ancestor")],
)
def test_a_base_it_cannot_check_exits_2(repo, base, cause):
    git(repo, "checkout", "--quiet", "-b", "elsewhere")
    commit_all(repo, "elsewhere")
    git(repo, "checkout", "--quiet", "main")

    result = _run(repo, "ledger-guard", "--base", base)

    assert result.returncode == 2
    assert cause in result.stderr
    assert "Traceback" not in result.stderr


def test_outside_a_repository_exits_2(tmp_path):
    ceiling = {"GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}

    result = _run(tmp_path, "ledger-guard", "--base", "HEAD", env=ceiling)

    assert result.returncode == 2
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.covers("2.4:AC-3")
def test_schemas_check_names_the_file_and_schemas_rewrites_it(tmp_path):
    missing = _run(tmp_path, "schemas", "--check")
    assert missing.returncode == 1
    assert "record.schema.json: missing" in missing.stderr

    assert _run(tmp_path, "schemas").returncode == 0
    assert _run(tmp_path, "schemas", "--check").returncode == 0

    write(tmp_path, "schemas/record.schema.json", "{}\n")
    stale = _run(tmp_path, "schemas", "--check")
    assert stale.returncode == 1
    assert "record.schema.json: differs" in stale.stderr
    assert "Traceback" not in stale.stderr

    assert _run(tmp_path, "schemas").returncode == 0
    assert _run(tmp_path, "schemas", "--check").returncode == 0


@pytest.mark.parametrize("args", [("schemas",), ("schemas", "--check")])
def test_an_unusable_schemas_directory_exits_1_without_a_traceback(tmp_path, args):
    write(tmp_path, "schemas", "a file, not a directory")

    result = _run(tmp_path, *args)

    assert result.returncode == 1
    assert "schemas" in result.stderr
    assert "Traceback" not in result.stderr
