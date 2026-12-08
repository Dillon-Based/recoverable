"""`scripts/fis_spike.sh` must not start an experiment on an estate that is not ready.

The script runs from a temporary copy with every external command stubbed, so
nothing here reaches AWS or the network.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

AWS_STUB = """\
echo "$*" >>"$STUB_ROOT/aws.calls"
case "$*" in
  *list-tasks*) echo arn:aws:ecs:us-east-1:000000000000:task/recoverable-demo/abc ;;
  *describe-tasks*) echo RUNNING ;;
  *describe-instance-information*) echo "$STUB_INSTANCE" ;;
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
    "bin/uv": 'if [[ "$1" == run ]]; then echo control-id; fi\n',
    "bin/curl": "echo '{}'\n",
    "bin/uuidgen": "echo 00000000-0000-0000-0000-000000000000\n",
    ".venv/bin/recoverable": 'echo "FAILURE http://alb.invalid: stub"\n',
}


@pytest.mark.p2
@pytest.mark.parametrize(
    "instance, message",
    [
        ("", "no Online managed instance"),
        ("mi-0123456789abcdef0", "consecutive successes"),
    ],
    ids=["sidecar-never-online", "no-clean-baseline"],
)
def test_unready_estate_starts_no_experiment(
    repo_root: Path, tmp_path: Path, instance: str, message: str
) -> None:
    script = tmp_path / "scripts" / "fis_spike.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "fis_spike.sh", script)
    for name, body in STUBS.items():
        stub = tmp_path / name
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)

    result = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "STUB_INSTANCE": instance,
            "FIS_SPIKE_READY_TIMEOUT": "0",
            "FIS_SPIKE_BASELINE_TIMEOUT": "0",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    calls = (tmp_path / "aws.calls").read_text()
    assert result.returncode != 0
    assert "Not ready" in result.stderr
    assert message in result.stderr
    assert "start-experiment" not in calls
