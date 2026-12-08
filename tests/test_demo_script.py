"""`scripts/demo.sh down`: the teardown check always follows the destroy.

The script runs from a temporary copy with `aws`, `terraform` and `uv` stubbed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

STUBS = {
    "aws": "exit 0\n",
    "terraform": """\
case "$*" in
  *destroy*) echo destroy >>"$STUB_ROOT/calls"; exit "$STUB_DESTROY" ;;
esac
""",
    "uv": 'echo "$*" >>"$STUB_ROOT/calls"; exit "$STUB_CHECK"\n',
}


@pytest.mark.p1
@pytest.mark.parametrize(
    "destroy, check, exit_code",
    [(0, 0, 0), (0, 1, 1), (0, 2, 2), (1, 0, 1), (1, 1, 1)],
    ids=["clean", "leftovers", "check-failed", "destroy-failed-but-clean", "both-failed"],
)
def test_check_follows_destroy_and_either_failure_fails_the_run(
    repo_root: Path, tmp_path: Path, destroy: int, check: int, exit_code: int
) -> None:
    script = tmp_path / "scripts" / "demo.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "demo.sh", script)
    (tmp_path / "bin").mkdir()
    for name, body in STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)

    result = subprocess.run(
        ["bash", str(script), "down"],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "STUB_DESTROY": str(destroy),
            "STUB_CHECK": str(check),
            "RECOVERABLE_STATE_BUCKET": "stub-bucket",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == exit_code, result.stderr
    assert (tmp_path / "calls").read_text().splitlines() == [
        "destroy",
        "run python scripts/teardown_check.py",
    ]


def test_card_image_is_published_and_ledger_rolls_out_first(repo_root: Path) -> None:
    script = (repo_root / "scripts/demo.sh").read_text()
    assert "SERVICES=(api payments-svc ledger-svc card-network)" in script
    build = script.index('docker push "$repository:latest"')
    ledger = script.index('-target=aws_ecs_service.ledger_svc')
    deploy = script.index('aws ecs update-service --region us-east-1 --cluster "$CLUSTER" --service recoverable-ledger-svc --force-new-deployment', ledger)
    stable = script.index('aws ecs wait services-stable --region us-east-1 --cluster "$CLUSTER" --services recoverable-ledger-svc', deploy)
    full = script.index('terraform -chdir=infra/estate apply -input=false -auto-approve\n', ledger)
    assert build < ledger < deploy < stable < full
