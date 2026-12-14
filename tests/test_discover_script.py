"""`scripts/discover.sh`: guard, run, guard again; secrets never outlive it; nothing is pushed.

The script runs from a temporary copy with `git`, `terraform` and `uv` stubbed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

# Each stub logs its call, then fails if the call matches STUB_FAIL.
_LOG = """\
echo "$(basename "$0") $*" >>"$STUB_ROOT/calls"
if [[ -n "$STUB_FAIL" && "$(basename "$0") $*" == *"$STUB_FAIL"* ]]; then
  if [[ -z "$STUB_AFTER" ]] || grep -q "$STUB_AFTER" "$STUB_ROOT/calls"; then exit 3; fi
fi
"""
STUBS = {
    "git": _LOG,
    "terraform": _LOG
    + """\
case "$*" in
  *"output -raw trace_bucket_name"*) echo stub-traces ;;
  *-out=*) for arg; do [[ "$arg" == -out=* ]] && echo secret >"${arg#-out=}"; done ;;
  *"show -json"*) echo '{"secret": true}' ;;
esac
""",
    "uv": _LOG,
    # No recoverable-terraform profile and nothing to export: the run never reaches the real CLI.
    "aws": "exit 1\n",
}


def _run(repo_root: Path, tmp_path: Path, *, fail: str = "", after: str = "", bucket: str = "stub-bucket"):
    script = tmp_path / "scripts" / "discover.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "discover.sh", script)
    shutil.copy(repo_root / "scripts" / "aws-creds.sh", script.parent / "aws-creds.sh")
    (tmp_path / "bin").mkdir()
    for name, body in STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)
    result = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "STUB_FAIL": fail,
            "STUB_AFTER": after,
            "RECOVERABLE_STATE_BUCKET": bucket,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    calls = tmp_path / "calls"
    return result, calls.read_text().splitlines() if calls.exists() else []


def _work_directory(calls: list[str]) -> Path:
    out = next(arg for call in calls for arg in call.split() if arg.startswith("-out="))
    return Path(out.removeprefix("-out=")).parent


def _steps(calls: list[str]) -> list[str]:
    """The calls that matter, by what they do."""
    names = ("git fetch origin main", "ledger-guard --base origin/main", " plan ", "recoverable discover")
    return [name.strip() for call in calls for name in names if name in call]


@pytest.mark.p1
@pytest.mark.covers("3.4:AC-2")
def test_a_run_guards_discovers_guards_again_and_leaves_no_secrets(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _run(repo_root, tmp_path)

    assert result.returncode == 0, result.stderr
    assert _steps(calls) == [
        "git fetch origin main",
        "ledger-guard --base origin/main",
        "plan",
        "recoverable discover",
        "ledger-guard --base origin/main",
    ]
    work = _work_directory(calls)
    assert (
        f"uv run recoverable discover --plan {work}/plan.json --state {work}/state.json "
        "--traces s3://stub-traces/traces/"
    ) in calls
    assert not work.exists()
    assert not [call for call in calls if " push" in call or " commit" in call]


@pytest.mark.p1
@pytest.mark.parametrize(
    ("fail", "after", "discovers", "creates_plan"),
    [
        ("git fetch", "", False, False),
        ("ledger-guard", "", False, False),
        ("show -json", "", False, True),
        ("recoverable discover", "", True, True),
        ("ledger-guard", "recoverable discover", True, True),
    ],
    ids=["fetch", "guard-before", "show", "discover", "guard-after"],
)
def test_a_failed_step_stops_the_run_with_its_exit_code(
    repo_root: Path, tmp_path: Path, fail: str, after: str, discovers: bool, creates_plan: bool
) -> None:
    result, calls = _run(repo_root, tmp_path, fail=fail, after=after)

    assert result.returncode == 3, result.stderr
    assert fail in calls[-1]
    assert any("recoverable discover" in call for call in calls) == discovers
    assert any("-out=" in call for call in calls) == creates_plan


@pytest.mark.p1
@pytest.mark.parametrize(
    ("fail", "after"),
    [("show -json", ""), ("recoverable discover", ""), ("ledger-guard", "recoverable discover")],
    ids=["show", "discover", "guard-after"],
)
def test_a_failed_step_after_the_plan_removes_the_work_directory(
    repo_root: Path, tmp_path: Path, fail: str, after: str
) -> None:
    result, calls = _run(repo_root, tmp_path, fail=fail, after=after)

    assert result.returncode == 3, result.stderr
    assert not _work_directory(calls).exists()


@pytest.mark.p1
def test_without_the_state_bucket_nothing_runs(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _run(repo_root, tmp_path, bucket="")

    assert result.returncode == 1
    assert "RECOVERABLE_STATE_BUCKET" in result.stderr
    assert calls == []
