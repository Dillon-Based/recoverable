"""The append-only guard over git (AD-6): CI checks all history, writers check before pushing.

Ledger and SLI files may only be added. Violations come back as git's own
`STATUS<tab>path` lines, each group under a line saying where the change is.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

APPEND_ONLY_PATHS = ("evidence/ledger", "slo/sli")

# Everything a user's config could use to hide a change from the commands below.
_PINNED_CONFIG = (
    "core.autocrlf=false",
    "core.fileMode=true",
    "core.fsmonitor=false",
    "core.quotePath=true",  # a path can then never span two lines of output
    "core.symlinks=true",
    "diff.autoRefreshIndex=true",
)
_DIFF_OPTIONS = (
    "--name-status",
    "--find-renames",
    "--ignore-submodules=none",
    "--no-relative",
    "--no-color",
)
# Set inside git hooks, and each would point the commands below somewhere other than `repo`.
_REDIRECTS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
)


class LedgerGuardError(RuntimeError):
    """The guard cannot check, so nothing may be concluded."""


class ShallowHistoryError(LedgerGuardError):
    """The history guard cannot prove anything on a shallow clone."""


def history_violations(repo: Path) -> list[str]:
    """Every change to an existing append-only file anywhere in the history of `HEAD`."""
    return _commit_violations(_full_clone_root(repo), "HEAD")


def violations_since(repo: Path, base: str) -> list[str]:
    """Changes to existing append-only files in `base..HEAD` and not yet committed.

    Each commit is checked on its own: a file added and then edited after `base`
    nets to "added", but would fail the history check for ever once pushed.
    """
    root = _full_clone_root(repo)
    resolved = _run(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{base}^{{commit}}")
    if resolved.returncode != 0:
        raise LedgerGuardError(f"unknown base {base!r}: it does not name a commit")
    commit = resolved.stdout.strip()
    ancestor = _run(root, "merge-base", "--is-ancestor", commit, "HEAD")
    if ancestor.returncode == 1:
        raise LedgerGuardError(f"base {base!r} is not an ancestor of HEAD; fetch and rebase onto it first")
    if ancestor.returncode != 0:
        raise LedgerGuardError(f"git merge-base failed: {ancestor.stderr.strip()}")

    violations = _commit_violations(root, f"{commit}..HEAD")
    # Both are needed: a staged edit undone in the working tree shows only in the index.
    for label, against_index in (("staged", ["--cached"]), ("uncommitted", [])):
        # U: an unresolved merge conflict cannot be shown to be unchanged.
        changed = _lines(
            root,
            "diff",
            *against_index,
            *_DIFF_OPTIONS,
            "--diff-filter=DMRTU",
            "HEAD",
            "--",
            *APPEND_ONLY_PATHS,
        )
        if changed:
            violations += [label, *changed]
    return violations


def _commit_violations(root: Path, revisions: str) -> list[str]:
    # `--diff-merges=separate`: by default a merge commit shows no diff, which would
    # let an edit made while merging pass. `--sparse`: without it, history
    # simplification drops some merges that removed a file one parent had.
    return _lines(
        root,
        "log",
        "--full-history",
        "--sparse",
        "--diff-merges=separate",
        "--diff-filter=DMRT",
        "--no-show-signature",
        "--format=commit %H",
        *_DIFF_OPTIONS,
        revisions,
        "--",
        *APPEND_ONLY_PATHS,
    )


def _full_clone_root(repo: Path) -> Path:
    """The top of the working tree, so the paths mean the same from any directory."""
    top = Path(_lines(repo, "rev-parse", "--show-toplevel")[0])
    if _lines(top, "rev-parse", "--is-shallow-repository") == ["true"]:
        raise ShallowHistoryError(f"{top} is a shallow clone; fetch full history (actions/checkout fetch-depth: 0)")
    return top


def _lines(repo: Path, *args: str) -> list[str]:
    result = _run(repo, *args)
    if result.returncode != 0:
        raise LedgerGuardError(f"git {args[0]} failed in {repo}: {result.stderr.strip()}")
    return [line for line in result.stdout.split("\n") if line]


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    config = [part for setting in _PINNED_CONFIG for part in ("-c", setting)]
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(repo), *config, *args],
            env={key: value for key, value in os.environ.items() if key not in _REDIRECTS},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,  # _lines reports a non-zero exit with git's stderr
        )
    except OSError as error:
        raise LedgerGuardError(f"cannot run git: {error}") from error
