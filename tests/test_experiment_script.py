"""`scripts/experiment.sh`: guard, run, guard again; nothing is committed or pushed.

The script runs from a temporary copy with `git` and `uv` stubbed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_STUB = """\
#!/usr/bin/env bash
echo "$(basename "$0") $*" >>"$STUB_ROOT/calls"
if [[ -n "$STUB_FAIL" && "$(basename "$0") $*" == *"$STUB_FAIL"* ]]; then exit 3; fi
"""


def _run(repo_root: Path, tmp_path: Path, *, fail: str = "", env: dict[str, str] | None = None):
    script = tmp_path / "scripts" / "experiment.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "experiment.sh", script)
    (tmp_path / "bin").mkdir()
    for name in ("git", "uv"):
        stub = tmp_path / "bin" / name
        stub.write_text(_STUB)
        stub.chmod(0o755)
    result = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "STUB_FAIL": fail,
            **({"COMPONENT": "card-network"} if env is None else env),
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    calls = tmp_path / "calls"
    return result, calls.read_text().splitlines() if calls.exists() else []


@pytest.mark.p1
def test_a_run_guards_experiments_and_guards_again(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _run(repo_root, tmp_path)

    assert result.returncode == 0, result.stderr
    assert calls == [
        "git fetch origin main",
        "uv run recoverable ledger-guard --base origin/main",
        "uv run recoverable experiment card-network",
        "uv run recoverable ledger-guard --base origin/main",
    ]


@pytest.mark.p1
def test_a_variant_is_passed_on(repo_root: Path, tmp_path: Path) -> None:
    _, calls = _run(repo_root, tmp_path, env={"COMPONENT": "redis", "VARIANT": "redis-forced-abort"})

    assert "uv run recoverable experiment redis --variant redis-forced-abort" in calls


@pytest.mark.p1
@pytest.mark.parametrize("fail", ["git fetch", "ledger-guard", "recoverable experiment"])
def test_a_failed_step_stops_the_run(repo_root: Path, tmp_path: Path, fail: str) -> None:
    result, calls = _run(repo_root, tmp_path, fail=fail)

    assert result.returncode == 3
    assert (fail in calls[-1]) == (fail != "recoverable experiment")
    assert (any("recoverable experiment" in c for c in calls)) == (fail == "recoverable experiment")


@pytest.mark.p1
def test_without_a_component_nothing_runs(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _run(repo_root, tmp_path, env={})

    assert result.returncode == 1
    assert "COMPONENT" in result.stderr
    assert calls == []


@pytest.mark.p1
def test_nothing_is_committed_or_pushed(repo_root: Path, tmp_path: Path) -> None:
    _, calls = _run(repo_root, tmp_path)

    assert not [c for c in calls if " push" in c or " commit" in c]


@pytest.mark.p1
def test_a_failed_experiment_still_runs_the_guard_and_keeps_its_exit_code(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _run(repo_root, tmp_path, fail="recoverable experiment")

    assert result.returncode == 3
    assert calls[-1] == "uv run recoverable ledger-guard --base origin/main"
    assert calls.count("uv run recoverable ledger-guard --base origin/main") == 2


@pytest.mark.p1
def test_a_failing_second_guard_fails_the_run(repo_root: Path, tmp_path: Path) -> None:
    script = tmp_path / "scripts" / "experiment.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "experiment.sh", script)
    (tmp_path / "bin").mkdir()
    for name in ("git", "uv"):
        stub = tmp_path / "bin" / name
        stub.write_text(_STUB)
        stub.chmod(0o755)
    # `uv` fails on the second ledger-guard call only; the first one passes.
    (tmp_path / "bin" / "uv").write_text(
        _STUB
        + 'if [[ "$*" == *ledger-guard* && "$(grep -c ledger-guard "$STUB_ROOT/calls")" -ge 2 ]]; then exit 4; fi\n'
    )
    result = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "STUB_FAIL": "",
            "COMPONENT": "card-network",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 4
    assert (tmp_path / "calls").read_text().count("ledger-guard") == 2
