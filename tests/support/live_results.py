"""Map pytest phase reports to the live verification statuses, and name the commit they ran on."""

from __future__ import annotations

import subprocess
from pathlib import Path

from recoverable.adapters.live_results import code_changes


def source_sha(root: Path) -> tuple[str, bool]:
    """The commit a run's results are recorded against, and whether the tree was dirty.

    Uncommitted code is not the commit HEAD names, so its observations carry no
    sha ("") and the trace reports them as invalid instead of counting them.
    Untracked files and a demo's own outputs do not make the tree dirty.
    Raises CalledProcessError outside git.
    """
    head = _git(root, "rev-parse", "HEAD")
    dirty = bool(code_changes(root, untracked=False))
    return ("" if dirty else head), dirty


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def status_of(phases: dict[str, str]) -> str:
    """One test's status from its pytest phase outcomes (`setup`, `call`, `teardown`).

    A setup that fails (no estate, no credentials) never reached a verdict: blocked.
    A failed call or teardown is a fail; a skip at any phase is skipped.
    """
    if phases.get("setup") == "failed":
        return "blocked"
    if "skipped" in phases.values():
        return "skipped"
    if "failed" in phases.values():
        return "fail"
    return "pass" if phases.get("call") == "passed" else "blocked"
