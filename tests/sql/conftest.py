"""Fixtures for the saved-query tests. `run` lives here because it needs pytest's `monkeypatch` and `capsys`;
the pure helpers are in tests/support/ledger_sql.py."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from recoverable.cli.main import main
from tests.support.ledger_sql import MERGED, merge_fixture_ledgers


@pytest.fixture
def run(repo_root, monkeypatch, capsys):
    """Run `recoverable sql ...` from the repo root; return the exit code, stdout and stderr."""
    monkeypatch.chdir(repo_root)

    def invoke(*args: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["recoverable", "sql", *args])
        try:
            main()
            code = 0
        except SystemExit as exc:
            code = exc.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return invoke


@pytest.fixture
def merged(repo_root, tmp_path) -> Path:
    """Every fixture ledger in one root."""
    return merge_fixture_ledgers(repo_root, tmp_path / MERGED)
