"""Run the `recoverable` CLI in a subprocess, cut off from the developer's GitHub settings."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_GITHUB = ("GITHUB_TOKEN", "GITHUB_API_URL", "GITHUB_REPOSITORY")


def run_cli(*args: str, env: dict[str, str] | None = None, cwd: Path = _ROOT) -> subprocess.CompletedProcess[str]:
    """`recoverable *args`; the inherited GitHub variables are removed, then `env` is added."""
    inherited = {key: value for key, value in os.environ.items() if key not in _GITHUB}
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=inherited | (env or {}),
    )
