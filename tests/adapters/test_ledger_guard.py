"""The pre-push guard (P0-002, R-004): only new files may follow the base."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from recoverable.adapters.ledger_guard import (
    LedgerGuardError,
    ShallowHistoryError,
    history_violations,
    violations_since,
)
from tests.builders import forecast_file
from tests.support.git_repo import commit_all, git, init_repo, write

pytestmark = pytest.mark.p0

LEDGER = "evidence/ledger/2026/first.jsonl"
SLI = "slo/sli/2026-12-07.jsonl"
CONTENT = '{"passed": false}\n'


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo whose HEAD already holds a ledger file, an SLI file and one other file."""
    repo = init_repo(tmp_path / "repo")
    for path in (LEDGER, SLI, "README.md"):
        write(repo, path, CONTENT)
    commit_all(repo, "base")
    return repo


@pytest.fixture
def base(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD")


def _modify(repo: Path, path: str) -> None:
    write(repo, path, '{"passed": true}\n')


def _rename(repo: Path, path: str) -> None:
    git(repo, "mv", path, f"{path}.moved")


def _move_out(repo: Path, path: str) -> None:
    git(repo, "mv", path, "elsewhere.jsonl")


def _delete(repo: Path, path: str) -> None:
    (repo / path).unlink()


def _symlink(repo: Path, path: str) -> None:
    (repo / path).unlink()
    (repo / path).symlink_to("elsewhere")


def _executable(repo: Path, path: str) -> None:
    (repo / path).chmod(0o755)


REWRITES = [
    (_modify, "M"),
    (_rename, "R100"),
    (_move_out, "D"),
    (_delete, "D"),
    (_symlink, "T"),
    (_executable, "M"),
]


def _reports(violations: list[str], status: str, path: str) -> bool:
    return any(line.split("\t")[:2] == [status, path] for line in violations)


def test_new_files_are_allowed_committed_staged_or_untracked(repo, base):
    write(repo, "evidence/ledger/2026/second.jsonl", "{}\n")
    commit_all(repo)
    write(repo, "slo/sli/staged.jsonl", "{}\n")
    git(repo, "add", "slo/sli/staged.jsonl")
    write(repo, "slo/sli/staged.jsonl", "{}\n{}\n")
    write(repo, "evidence/ledger/2026/untracked.jsonl", "{}\n")

    assert violations_since(repo, base) == []


@pytest.mark.parametrize("path", [LEDGER, SLI])
@pytest.mark.parametrize(("rewrite", "status"), REWRITES)
def test_a_committed_rewrite_is_reported(repo, base, rewrite, status, path):
    rewrite(repo, path)
    commit_all(repo)

    assert _reports(violations_since(repo, base), status, path)
    assert _reports(history_violations(repo), status, path)


@pytest.mark.parametrize(("rewrite", "status"), [(_modify, "M"), (_delete, "D")])
def test_an_uncommitted_rewrite_of_an_sli_file_is_reported(repo, base, rewrite, status):
    rewrite(repo, SLI)

    assert _reports(violations_since(repo, base), status, SLI)


@pytest.mark.parametrize("staged", [True, False], ids=["staged", "unstaged"])
@pytest.mark.parametrize(("rewrite", "status"), [(_modify, "M"), (_delete, "D"), (_executable, "M"), (_symlink, "T")])
def test_an_uncommitted_rewrite_is_reported(repo, base, rewrite, status, staged):
    rewrite(repo, LEDGER)
    if staged:
        git(repo, "add", "--all")

    assert _reports(violations_since(repo, base), status, LEDGER)


def test_a_staged_rename_is_reported(repo, base):
    _rename(repo, LEDGER)

    assert _reports(violations_since(repo, base), "R100", LEDGER)


def test_an_unresolved_conflict_is_reported_even_with_the_old_content_back(repo, base):
    git(repo, "checkout", "--quiet", "-b", "side")
    write(repo, LEDGER, '{"on": "side"}\n')
    commit_all(repo, "side")
    git(repo, "checkout", "--quiet", "main")
    write(repo, LEDGER, '{"on": "main"}\n')
    tip = commit_all(repo, "main")
    with pytest.raises(subprocess.CalledProcessError):
        git(repo, "merge", "--quiet", "side")
    write(repo, LEDGER, '{"on": "main"}\n')

    assert _reports(violations_since(repo, tip), "U", LEDGER)


def test_a_staged_edit_undone_in_the_working_tree_is_reported(repo, base):
    _modify(repo, LEDGER)
    git(repo, "add", LEDGER)
    write(repo, LEDGER, CONTENT)

    assert _reports(violations_since(repo, base), "M", LEDGER)


def test_a_file_added_after_the_base_then_modified_is_reported(repo, base):
    added = "evidence/ledger/2026/second.jsonl"
    write(repo, added, "{}\n")
    commit_all(repo)
    _modify(repo, added)
    commit_all(repo)

    assert _reports(violations_since(repo, base), "M", added)


def test_a_change_then_reverted_is_reported(repo, base):
    _modify(repo, LEDGER)
    commit_all(repo)
    write(repo, LEDGER, CONTENT)
    commit_all(repo)

    assert _reports(violations_since(repo, base), "M", LEDGER)


def _diverge(repo: Path) -> None:
    """Leave `main` and `side` one commit apart each, with `main` checked out."""
    git(repo, "checkout", "--quiet", "-b", "side")
    write(repo, "evidence/ledger/2026/side.jsonl", '{"on": "side"}\n')
    commit_all(repo, "side")
    git(repo, "checkout", "--quiet", "main")
    write(repo, "evidence/ledger/2026/main.jsonl", '{"on": "main"}\n')
    commit_all(repo, "main")


def test_merging_two_sets_of_new_files_is_allowed(repo, base):
    _diverge(repo)
    git(repo, "merge", "--quiet", "--no-edit", "side")

    assert violations_since(repo, base) == []
    assert history_violations(repo) == []


@pytest.mark.parametrize(("rewrite", "status"), [(_modify, "M"), (_delete, "D")])
def test_an_edit_made_only_in_a_merge_commit_is_reported(repo, base, rewrite, status):
    _diverge(repo)
    git(repo, "merge", "--quiet", "--no-commit", "side")
    rewrite(repo, LEDGER)
    commit_all(repo, "merge side")

    assert _reports(violations_since(repo, base), status, LEDGER)


def test_a_merge_that_drops_a_file_the_base_added_is_reported(repo):
    _diverge(repo)
    tip_of_main = git(repo, "rev-parse", "main")
    git(repo, "checkout", "--quiet", "side")
    git(repo, "merge", "--quiet", "--no-commit", "main")
    git(repo, "rm", "--quiet", "--force", "evidence/ledger/2026/main.jsonl")
    commit_all(repo, "merge main")

    violations = violations_since(repo, tip_of_main)

    assert _reports(violations, "D", "evidence/ledger/2026/main.jsonl")


def test_a_later_repair_does_not_hide_a_merge_that_dropped_an_older_file(repo):
    root = git(repo, "rev-parse", "HEAD")
    older = "evidence/ledger/2026/older.jsonl"
    write(repo, older, "{}\n")
    added = commit_all(repo)
    write(repo, "README.md", "later")
    tip = commit_all(repo)
    git(repo, "checkout", "--quiet", "-b", "side", root)
    write(repo, "side.txt", "side")
    commit_all(repo)
    git(repo, "merge", "--quiet", "--no-commit", added)
    git(repo, "rm", "--quiet", "--force", older)
    commit_all(repo, "drop")
    git(repo, "merge", "--quiet", "--no-commit", tip)
    git(repo, "checkout", tip, "--", older)
    commit_all(repo, "repair")

    assert _reports(violations_since(repo, tip), "D", older)


def test_other_paths_may_change(repo, base):
    write(repo, "evidence/notes.md", "one")
    commit_all(repo)
    write(repo, "evidence/notes.md", "two")
    (repo / "README.md").unlink()
    commit_all(repo)
    write(repo, "evidence/notes.md", "three")

    assert violations_since(repo, base) == []


def test_a_subdirectory_gives_the_same_answer(repo, base):
    _modify(repo, LEDGER)
    commit_all(repo)
    below = repo / "docs"
    below.mkdir()

    assert violations_since(below, base) == violations_since(repo, base) != []


def test_touching_a_file_without_changing_it_is_allowed(repo, base):
    (repo / LEDGER).touch()

    assert violations_since(repo, base) == []


HOSTILE_CONFIG = {
    "core.autocrlf": "true",
    "core.fileMode": "false",
    "core.symlinks": "false",
    "diff.autoRefreshIndex": "false",
    "diff.ignoreSubmodules": "all",
    "diff.relative": "true",
    "diff.renames": "false",
    "log.diffMerges": "off",
    "log.showSignature": "true",
}


@pytest.mark.parametrize(("rewrite", "status"), REWRITES)
def test_git_config_cannot_hide_a_rewrite(repo, base, rewrite, status):
    rewrite(repo, LEDGER)
    commit_all(repo)
    for key, value in HOSTILE_CONFIG.items():
        git(repo, "config", key, value)

    assert _reports(violations_since(repo, base), status, LEDGER)


def test_a_replace_ref_cannot_hide_a_rewrite(repo, base):
    _modify(repo, LEDGER)
    head = commit_all(repo)
    git(repo, "replace", head, base)

    assert _reports(violations_since(repo, base), "M", LEDGER)


def test_file_mode_config_cannot_hide_an_uncommitted_chmod(repo, base):
    git(repo, "config", "core.fileMode", "false")
    _executable(repo, LEDGER)

    assert _reports(violations_since(repo, base), "M", LEDGER)


def test_autocrlf_config_cannot_hide_new_line_endings(repo, base):
    git(repo, "config", "core.autocrlf", "true")
    (repo / LEDGER).write_bytes(CONTENT.replace("\n", "\r\n").encode())

    assert _reports(violations_since(repo, base), "M", LEDGER)


def test_auto_refresh_config_cannot_turn_a_touch_into_a_rewrite(repo, base):
    git(repo, "config", "diff.autoRefreshIndex", "false")
    os.utime(repo / LEDGER, (0, 0))

    assert violations_since(repo, base) == []


@pytest.mark.parametrize("variable", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"])
def test_an_inherited_git_variable_cannot_redirect_the_guard(repo, base, tmp_path, monkeypatch, variable):
    _modify(repo, LEDGER)
    commit_all(repo)
    monkeypatch.setenv(variable, str(tmp_path / "elsewhere"))

    violations = violations_since(repo, base)

    assert _reports(violations, "M", LEDGER)
    assert "uncommitted" not in violations and "staged" not in violations


# --- cannot check: fail closed --------------------------------------------


@pytest.mark.parametrize("unknown", ["no-such-ref", "--all", "0" * 40, ""])
def test_an_unknown_base_is_refused(repo, unknown):
    with pytest.raises(LedgerGuardError, match="unknown base"):
        violations_since(repo, unknown)


def test_a_base_that_is_not_an_ancestor_is_refused(repo, base):
    _diverge(repo)

    with pytest.raises(LedgerGuardError, match="not an ancestor"):
        violations_since(repo, "side")


@pytest.mark.parametrize("check", [history_violations, lambda path: violations_since(path, "HEAD")])
def test_a_directory_outside_any_repository_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: Callable[[Path], list[str]]
):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))

    with pytest.raises(LedgerGuardError, match="not a git repository"):
        check(tmp_path)


def test_a_shallow_clone_is_refused(repo, tmp_path):
    write(repo, "README.md", "two")
    commit_all(repo)
    git(tmp_path, "clone", "--quiet", "--depth", "1", f"file://{repo}", "shallow")

    with pytest.raises(ShallowHistoryError, match="fetch-depth: 0"):
        violations_since(tmp_path / "shallow", "HEAD")


def test_a_missing_git_is_refused(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    with pytest.raises(LedgerGuardError, match="cannot run git"):
        violations_since(repo, "HEAD")


@pytest.mark.covers("15.1:verify")
def test_guard_flags_an_edited_forecast(repo, base, repo_root):
    source = forecast_file(repo_root)
    path = f"evidence/ledger/2026/{source.name}"
    content = source.read_text(encoding="utf-8")
    write(repo, path, content)
    commit_all(repo)
    assert violations_since(repo, base) == []
    write(repo, path, content.replace('"pr": 42', '"pr": 43'))
    commit_all(repo)
    assert _reports(violations_since(repo, base), "M", path)
