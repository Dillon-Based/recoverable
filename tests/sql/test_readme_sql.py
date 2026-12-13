"""The README's "Ask the ledger" commands print the output shown under each."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

import pytest

from tests.support.ledger_sql import FIXTURES, GRAPH

pytestmark = pytest.mark.covers("12.5:verify")

# A one-command `sh` block followed by the `text` block holding its output.
COMMAND_THEN_OUTPUT = re.compile(r"^```sh\n([^\n]+)\n```\n\n```text\n(.*?)^```$", re.DOTALL | re.MULTILINE)
FIXTURE_FILES = [
    "--ledger",
    f"{FIXTURES}/full-coverage-one-failed",
    "--graph",
    GRAPH,
]


def _documented(repo_root: Path) -> list[tuple[list[str], str]]:
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Ask the ledger\n")[1].split("\n## ")[0]
    pairs = [(shlex.split(command), output) for command, output in COMMAND_THEN_OUTPUT.findall(section)]
    # A command block without an output block would otherwise go unrun.
    assert section.count("```sh\n") == len(pairs)
    # One documented command per saved query, so no caller can loop over an empty or partial list.
    assert sorted(argv[4] for argv, _ in pairs) == sorted(p.stem for p in (repo_root / "sql/queries").glob("*.sql"))
    assert pairs
    return pairs


def _run(repo_root: Path, argv: list[str]) -> str:
    result = subprocess.run(argv, cwd=repo_root, capture_output=True, text=True)
    assert result.returncode == 0, (argv, result.stderr)
    return result.stdout


@pytest.mark.p2
def test_there_is_one_command_per_saved_query(repo_root):
    commands = [argv for argv, _ in _documented(repo_root)]

    assert all(argv[:4] == ["uv", "run", "recoverable", "sql"] and "--as-of" in argv for argv in commands)
    assert len(commands) == 4


@pytest.mark.p2
def test_each_command_prints_the_output_shown(repo_root):
    for argv, output in _documented(repo_root):
        assert _run(repo_root, argv) == output, argv


@pytest.mark.p2
def test_each_command_runs_on_fixture_files_with_the_same_header(repo_root):
    for argv, output in _documented(repo_root):
        # The last of a repeated option wins.
        out = _run(repo_root, [*argv, *FIXTURE_FILES])

        assert out.splitlines()[0].split() == output.splitlines()[0].split(), argv
