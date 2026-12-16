"""Throwaway git repositories, isolated from the developer's own git config."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ISOLATED = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "recoverable-tests",
    "GIT_AUTHOR_EMAIL": "tests@example.invalid",
    "GIT_COMMITTER_NAME": "recoverable-tests",
    "GIT_COMMITTER_EMAIL": "tests@example.invalid",
}


# Inherited from a git hook, these would send the commands to the developer's own repository.
_REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")


def git(repo: Path, *args: str) -> str:
    inherited = {key: value for key, value in os.environ.items() if key not in _REDIRECTS}
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=inherited | _ISOLATED,
    ).stdout.strip()


def init_repo(repo: Path) -> Path:
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet", "--initial-branch=main")
    return repo


def write(repo: Path, relpath: str, content: str) -> Path:
    target = repo / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def commit_all(repo: Path, message: str = "change") -> str:
    """Commit every change in the working tree and return the new commit id."""
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def scratch_checkout(parent: Path) -> Path:
    """A clone with its own bare `origin`, so a test that fetches never reaches a real remote."""
    origin = parent / "origin.git"
    origin.mkdir(parents=True)
    git(origin, "init", "--quiet", "--bare", "--initial-branch=main")
    checkout = init_repo(parent / "checkout")
    commit_all(checkout, "start")
    git(checkout, "remote", "add", "origin", str(origin))
    git(checkout, "push", "--quiet", "origin", "main")
    return checkout
