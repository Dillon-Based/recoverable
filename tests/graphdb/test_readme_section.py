"""The README's graph-database section prints what it documents (epic-graph-database R4, story 10.4).

Needs `make graphdb-up`; with the database absent it fails rather than skips.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.graphdb, pytest.mark.p2]

REPO = Path(__file__).resolve().parents[2]
QUERY_THEN_OUTPUT = re.compile(
    r"^```sh\n(uv run recoverable graphdb query [^\n]+)\n```\n\n```json\n(.*?)^```", re.DOTALL | re.MULTILINE
)


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "recoverable.cli", *args], cwd=REPO, capture_output=True, text=True
    )


@pytest.mark.covers("10.4:verify")
def test_documented_queries_print_the_documented_output() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    section = readme[readme.index("\n## Graph database\n") :]
    pairs = QUERY_THEN_OUTPUT.findall(section)
    assert [shlex.split(command)[5] for command, _ in pairs] == [
        "blast-radius",
        "critical-dependencies",
        "concentration-risks",
    ]
    loaded = _cli("graphdb", "load")
    assert loaded.returncode == 0, loaded.stderr
    for command, documented in pairs:
        run = _cli(*shlex.split(command)[3:])
        assert run.returncode == 0, (command, run.stderr)
        assert run.stdout == documented, command
