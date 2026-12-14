"""`scripts/fis_spike.sh`: its readiness gate and the AWS commands it issues.

The script runs from a temporary copy with every external command stubbed, so
nothing here reaches AWS or the network. The `aws` stub accepts only exact
`service operation` pairs, as the real CLI does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

AWS_STUB = """\
echo "$1 $2" >>"$STUB_ROOT/aws.calls"
case "$1 $2" in
  "sts get-caller-identity") ;;
  "ecs list-tasks") echo arn:aws:ecs:us-east-1:000000000000:task/recoverable-demo/abc arn:aws:ecs:us-east-1:000000000000:task/recoverable-demo/def ;;
  "ecs describe-tasks") echo RUNNING ;;
  "ssm describe-instance-information")
    case "$*" in
      *"/def"*) echo "${STUB_SECOND_INSTANCE-$STUB_INSTANCE}" ;;
      *) echo "$STUB_INSTANCE" ;;
    esac ;;
  "fis start-experiment") echo EXPexample ;;
  "fis get-experiment")
    case "$*" in
      *"--output json"*) echo '{}' ;;
      *) echo completed ;;
    esac ;;
  "ssm list-command-invocations") echo '{}' ;;
  *) echo "unknown aws command: $1 $2" >&2; exit 252 ;;
esac
"""
TERRAFORM_STUB = """\
case "$*" in
  *api_url) echo http://alb.invalid ;;
  *) echo EXTexample ;;
esac
"""
STUBS = {
    "bin/aws": AWS_STUB,
    "bin/terraform": TERRAFORM_STUB,
    "bin/uv": """\
case "$*" in
  *fis_spike_verdict.py*) echo "verdict ran" ;;
  run*) echo control-id ;;
esac
""",
    "bin/curl": "echo '{}'\n",
    "bin/uuidgen": "echo 00000000-0000-0000-0000-000000000000\n",
    "bin/sleep": "exit 0\n",
    ".venv/bin/recoverable": 'for _ in {1..30}; do echo "$STUB_PROBE http://alb.invalid: stub"; done\n',
}


def _run(repo_root: Path, tmp_path: Path, **stub_env: str) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "scripts" / "fis_spike.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "fis_spike.sh", script)
    for name, body in STUBS.items():
        stub = tmp_path / name
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)
    return subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            **stub_env,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.p2
@pytest.mark.parametrize(
    ("instance", "message"),
    [
        ("", "no Online managed instance"),
        ("mi-0123456789abcdef0", "consecutive successes"),
    ],
    ids=["sidecar-never-online", "no-clean-baseline"],
)
@pytest.mark.covers("1.3:AC-1")
def test_unready_estate_starts_no_experiment(repo_root: Path, tmp_path: Path, instance: str, message: str) -> None:
    result = _run(
        repo_root,
        tmp_path,
        STUB_INSTANCE=instance,
        STUB_PROBE="FAILURE",
        FIS_SPIKE_READY_TIMEOUT="0",
        FIS_SPIKE_BASELINE_TIMEOUT="0",
    )

    calls = (tmp_path / "aws.calls").read_text()
    assert result.returncode != 0
    assert "Not ready" in result.stderr
    assert message in result.stderr
    assert "fis start-experiment" not in calls


@pytest.mark.p2
@pytest.mark.covers("1.3:AC-1")
def test_ready_estate_runs_the_experiment_through_to_the_verdict(repo_root: Path, tmp_path: Path) -> None:
    result = _run(repo_root, tmp_path, STUB_INSTANCE="mi-0123456789abcdef0", STUB_PROBE="SUCCESS")

    calls = (tmp_path / "aws.calls").read_text().splitlines()
    assert result.returncode == 0, result.stderr
    assert "Experiment EXPexample started" in result.stdout
    assert "verdict ran" in result.stdout
    assert calls.count("fis start-experiment") == 1


@pytest.mark.p2
def test_second_sidecar_offline_starts_no_experiment(repo_root: Path, tmp_path: Path) -> None:
    result = _run(
        repo_root,
        tmp_path,
        STUB_INSTANCE="mi-0123456789abcdef0",
        STUB_SECOND_INSTANCE="",
        STUB_PROBE="SUCCESS",
        FIS_SPIKE_READY_TIMEOUT="0",
    )
    assert result.returncode != 0
    assert "no Online managed instance" in result.stderr
    assert "fis start-experiment" not in (tmp_path / "aws.calls").read_text()
