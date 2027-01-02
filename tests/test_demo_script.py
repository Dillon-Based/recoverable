"""`scripts/demo.sh down`: the teardown check always follows the destroy.

The script runs from a temporary copy with `aws`, `terraform` and `uv` stubbed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

STUBS = {
    "aws": """\
case "$*" in
  *"ecs describe-services"*)
    echo '[{"name":"recoverable-api","ids":["api-deployment"]},{"name":"recoverable-payments-svc","ids":["payments-deployment"]},{"name":"recoverable-ledger-svc","ids":["ledger-deployment"]},{"name":"recoverable-card-network","ids":["card-deployment"]}]' ;;
  *"s3api list-objects-v2"*) echo 1 ;;
  *"s3api list-buckets"*) echo '["stub-bucket"]' ;;
esac
""",
    "terraform": """\
case "$*" in
  *destroy*) echo destroy >>"$STUB_ROOT/calls"; exit "$STUB_DESTROY" ;;
  *"state pull"*) echo '{"lineage":"estate-a","serial":3}' ;;
  *"state list"*) echo aws_db_instance.postgres ;;
  *"output -raw trace_bucket_name"*) echo traces ;;
esac
""",
    "uv": 'echo "$*" >>"$STUB_ROOT/calls"; exit "$STUB_CHECK"\n',
}


@pytest.mark.p1
@pytest.mark.parametrize(
    ("destroy", "check", "exit_code"),
    [(0, 0, 0), (0, 1, 1), (0, 2, 2), (1, 0, 1), (1, 1, 1)],
    ids=["clean", "leftovers", "check-failed", "destroy-failed-but-clean", "both-failed"],
)
@pytest.mark.covers("1.1:AC-3", "1.2:AC-4", "1.10:AC-1", "1.12:verify", "7.6:verify")
@pytest.mark.parametrize("capture", ["direct", "recorder-unavailable", "recording"])
def test_check_follows_destroy_and_either_failure_fails_the_run(
    repo_root: Path, tmp_path: Path, destroy: int, check: int, exit_code: int, capture: str
) -> None:
    script = tmp_path / "scripts" / "demo.sh"
    script.parent.mkdir()
    shutil.copy(repo_root / "scripts" / "demo.sh", script)
    shutil.copy(repo_root / "scripts" / "aws-creds.sh", script.parent / "aws-creds.sh")
    (tmp_path / "bin").mkdir()
    for name, body in STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)

    progress = tmp_path / "progress"
    progress.mkdir()
    result = subprocess.run(
        ["bash", str(script), "down"],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "STUB_DESTROY": str(destroy),
            "STUB_CHECK": str(check),
            "RECOVERABLE_STATE_BUCKET": "stub-bucket",
            "RECOVERABLE_LIVE_RESULTS": str(tmp_path / "manifest.json") if capture == "recorder-unavailable" else "",
            "RECOVERABLE_DEMO_EVIDENCE_DIR": str(progress) if capture == "recording" else "",
            "RECOVERABLE_DEMO_EVIDENCE_PYTHON": sys.executable,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == exit_code, result.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    unavailable = capture == "recorder-unavailable"
    assert [c.split(" down ")[0] for c in calls] == [
        *(["run python -m scripts.demo_evidence"] if unavailable else []),
        "destroy",
        "run python scripts/teardown_check.py",
    ]
    assert ("continuing without capture" in result.stderr) == unavailable
    recorded = {path.name: path.read_text() for path in progress.iterdir()}
    if capture != "recording":
        assert recorded == {}
    else:
        assert recorded["estate"].startswith("estate-a 3\n")
        assert "api-deployment" in recorded["estate"]
        assert recorded["trace-bucket"] == "traces\n"
        assert ("bootstrap-ok" in recorded) == (exit_code == 0)
        assert ("trace-bucket-removed" in recorded) == (exit_code == 0)


@pytest.mark.covers("1.1:AC-1")
def test_card_image_is_published_and_ledger_rolls_out_first(repo_root: Path) -> None:
    script = (repo_root / "scripts/demo.sh").read_text()
    assert "SERVICES=(api payments-svc ledger-svc card-network)" in script
    build = script.index('docker push "$repository:latest"')
    ledger = script.index("-target=aws_ecs_service.ledger_svc")
    deploy = script.index(
        'aws ecs update-service --region us-east-1 --cluster "$CLUSTER" --service recoverable-ledger-svc --force-new-deployment',
        ledger,
    )
    stable = script.index(
        'aws ecs wait services-stable --region us-east-1 --cluster "$CLUSTER" --services recoverable-ledger-svc', deploy
    )
    full = script.index("terraform -chdir=infra/estate apply -input=false -auto-approve\n", ledger)
    assert build < ledger < deploy < stable < full


# --- `demo.sh demo`: the whole loop against stubbed commands -------------------------------

DEMO_LOG = """\
echo "$(basename "$0") $*" >>"$STUB_ROOT/calls"
echo "$(basename "$0") ${AWS_ACCESS_KEY_ID:-none}" >>"$STUB_ROOT/keys"
if [[ -n "${STUB_FAIL:-}" && "$(basename "$0") $*" == *"$STUB_FAIL"* ]]; then exit 3; fi
"""
# Stubs write what the real commands would: a Discovery Record, Experiment Records, Runbooks, the report.
DEMO_UV = (
    DEMO_LOG
    + """\
case "$*" in
  *"recoverable discover"*)
    [[ -n "${STUB_NO_DISCOVERY:-}" ]] || { mkdir -p evidence/ledger/2026; echo '{}' >evidence/ledger/2026/20261209T000000Z-discovery-01A.jsonl; }
    [[ -z "${STUB_TWO_DISCOVERIES:-}" ]] || echo '{}' >evidence/ledger/2026/20261209T000002Z-discovery-01B.jsonl ;;
  *"recoverable experiment "*)
    component=${!#}
    [[ "$component" == "${STUB_NO_RECORD:-}" ]] || { mkdir -p evidence/ledger/2026; printf '{"target_component": "%s"}\\n' "$component" >"evidence/ledger/2026/20261209T000001Z-experiment-$component.jsonl"; }
    [[ "$component" != "${STUB_TWO_RECORDS:-}" ]] || printf '{"target_component": "%s"}\\n' "$component" >"evidence/ledger/2026/20261209T000003Z-experiment-$component-2.jsonl" ;;
  *"recoverable runbooks"*) [[ -n "${STUB_NO_RUNBOOKS:-}" ]] || { mkdir -p runbooks; echo x >runbooks/view-balance.md; } ;;
  *"recoverable report"*) { mkdir -p site/report/data; echo '{}' >site/report/data/site-data.json; [[ -n "${STUB_NO_REPORT:-}" ]] || echo x >site/report/index.html; } ;;
esac
"""
)
# The dashboard build of scripts/build-pages.sh: the stub writes site/index.html.
DEMO_NPM = (
    DEMO_LOG
    + """\
case "$*" in
  *"run build"*) [[ -n "${STUB_NO_DASHBOARD:-}" ]] || { mkdir -p site; echo x >site/index.html; } ;;
esac
"""
)
DEMO_STUBS = {
    # The recoverable-terraform profile exists only when STUB_TF_PROFILE is set.
    "aws": 'case "$*" in\n'
    '  "configure export-credentials --format env") echo "export AWS_ACCESS_KEY_ID=fresh" ;;\n'
    '  "configure get credential_process --profile recoverable-terraform")\n'
    '    [[ -n "${STUB_TF_PROFILE:-}" ]] || exit 1; echo "aws configure export-credentials --profile default" ;;\n'
    "esac\n",
    "conftest": "exit 0\n",
    "docker": "exit 0\n",
    "git": DEMO_LOG,
    "npm": DEMO_NPM,
    "terraform": 'echo "terraform $*" >>"$STUB_ROOT/calls"\n'
    'echo "terraform ${AWS_ACCESS_KEY_ID:-none} ${AWS_PROFILE:-none}" >>"$STUB_ROOT/keys"\n'
    'case "$*" in *"output -raw alb_url"*) echo http://alb.stub ;; *"output -raw"*) echo repo.stub/x ;; esac\n',
    "uv": DEMO_UV,
}
# The real scripts run as they would for an operator, except that they find their stubs on PATH.
SUBSCRIPTS = '#!/usr/bin/env bash\ncd "$(dirname "$0")/.."\n{body}'


def _demo(repo_root: Path, tmp_path: Path, seed: tuple[str, ...] = (), **env: str):
    for name in seed:
        old = tmp_path / "evidence" / "ledger" / "2025" / name
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text('{"target_component": "redis"}\n')
    (tmp_path / "scripts").mkdir()
    for name in ("demo.sh", "discover.sh", "experiment.sh", "build-pages.sh", "aws-creds.sh"):
        shutil.copy(repo_root / "scripts" / name, tmp_path / "scripts" / name)
    shutil.copy(repo_root / "experiments.yaml", tmp_path / "experiments.yaml")
    (tmp_path / "bin").mkdir()
    for name, body in DEMO_STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)
    result = subprocess.run(
        ["bash", str(tmp_path / "scripts" / "demo.sh"), "demo"],
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STUB_ROOT": str(tmp_path),
            "RECOVERABLE_STATE_BUCKET": "stub-bucket",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = (tmp_path / "calls").read_text().splitlines() if (tmp_path / "calls").exists() else []
    return result, calls


TARGETS = ["card-network", "api", "payments-svc", "ledger-svc", "postgres", "redis"]


def _destroys(calls: list[str]) -> list[str]:
    """The Terraform calls that destroy; `-chdir=...` comes before the subcommand."""
    return [call for call in calls if call.startswith("terraform ") and "destroy" in call]


@pytest.mark.p1
@pytest.mark.covers("7.4:AC-1", "7.6:verify")
def test_a_full_run_calls_each_step_once_in_order_and_exits_zero(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _demo(repo_root, tmp_path)

    assert result.returncode == 0, result.stderr
    steps = [
        "recoverable probe --catalog http://alb.stub --duration 60",
        "recoverable discover",
        "recoverable runbooks",
        *(f"recoverable experiment {component}" for component in TARGETS),
        "recoverable forecast --what-if",
        "recoverable report",
    ]
    seen = [step for call in calls for step in steps if f"uv run {step}" in call and not call.startswith("git")]
    assert seen == steps
    assert "forced-abort" not in " ".join(calls) and "--variant" not in " ".join(calls)
    assert "make demo-down" in result.stdout and "git add evidence/ledger runbooks state what-if" in result.stdout


@pytest.mark.p1
def test_only_terraform_gets_exported_credentials(repo_root: Path, tmp_path: Path) -> None:
    """`aws login` credentials last 15 minutes: an export shared by the whole run expires during the
    Experiments, so each Terraform call exports its own and the Python steps refresh from the login cache."""
    result, _ = _demo(repo_root, tmp_path)

    assert result.returncode == 0, result.stderr
    keys = (tmp_path / "keys").read_text().splitlines()
    assert {line for line in keys if line.startswith("terraform ")} == {"terraform fresh none"}
    assert {line for line in keys if line.startswith("uv ")} == {"uv none"}


@pytest.mark.p1
def test_terraform_uses_the_refreshing_profile_when_it_exists(repo_root: Path, tmp_path: Path) -> None:
    """With the recoverable-terraform profile the provider refreshes its own keys mid-apply, so
    Terraform runs on the profile alone: no exported keys, not even ones the shell carries."""
    result, _ = _demo(repo_root, tmp_path, STUB_TF_PROFILE="1", AWS_ACCESS_KEY_ID="shell-key")

    assert result.returncode == 0, result.stderr
    keys = (tmp_path / "keys").read_text().splitlines()
    assert {line for line in keys if line.startswith("terraform ")} == {"terraform none recoverable-terraform"}


@pytest.mark.p1
def test_exported_login_keys_stop_the_run_before_any_step(repo_root: Path, tmp_path: Path) -> None:
    """Keys exported from `aws login` expire 15 minutes later and override it everywhere; a first
    demo-up outlives them and leaves an errored.tfstate. Refuse to start and say how to clear them."""
    result, calls = _demo(
        repo_root, tmp_path, AWS_ACCESS_KEY_ID="stale", AWS_CREDENTIAL_EXPIRATION="2026-12-11T16:00:00Z"
    )

    assert result.returncode == 1
    assert "unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CREDENTIAL_EXPIRATION" in result.stderr
    assert not (tmp_path / "keys").exists() and calls == []


@pytest.mark.p1
@pytest.mark.covers("7.4:AC-3")
def test_the_run_runs_no_git_command_but_the_guards_fetch(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _demo(repo_root, tmp_path)

    assert result.returncode == 0, result.stderr
    git = {call for call in calls if call.startswith("git ")}
    assert git == {"git fetch origin main"}


@pytest.mark.p1
@pytest.mark.parametrize(
    ("env", "named", "later"),
    [
        ({"STUB_FAIL": "recoverable experiment api"}, "step failed: experiment api", "recoverable report"),
        ({"STUB_FAIL": "recoverable probe"}, "step failed: probe", "recoverable discover"),
        ({"STUB_FAIL": "recoverable discover"}, "step failed: discover", "recoverable runbooks"),
        ({"STUB_NO_DISCOVERY": "1"}, "step failed: check: expected exactly one new Discovery Record", "make demo-down"),
        (
            {"STUB_NO_RECORD": "redis"},
            "step failed: check: expected exactly one new Experiment Record for redis",
            "make demo-down",
        ),
        (
            {"STUB_TWO_RECORDS": "api"},
            "step failed: check: expected exactly one new Experiment Record for api",
            "make demo-down",
        ),
        (
            {"STUB_TWO_DISCOVERIES": "1"},
            "step failed: check: expected exactly one new Discovery Record",
            "make demo-down",
        ),
        ({"STUB_NO_RUNBOOKS": "1"}, "step failed: check: no Runbook was regenerated", "make demo-down"),
        ({"STUB_NO_REPORT": "1"}, "step failed: check: report site/report/index.html was not built", "make demo-down"),
        ({"STUB_NO_DASHBOARD": "1"}, "step failed: check: dashboard site/index.html was not built", "make demo-down"),
        ({"STUB_FAIL": "recoverable report"}, "step failed: report", "make demo-down"),
    ],
    ids=[
        "experiment",
        "probe",
        "discover",
        "no-discovery-record",
        "no-experiment-record",
        "two-experiment-records",
        "two-discovery-records",
        "no-runbooks",
        "no-report",
        "no-dashboard",
        "report-fails",
    ],
)
@pytest.mark.covers("7.4:AC-2", "7.6:verify")
def test_a_failure_stops_the_run_and_names_the_step(
    repo_root: Path, tmp_path: Path, env: dict[str, str], named: str, later: str
) -> None:
    result, calls = _demo(repo_root, tmp_path, **env)

    assert result.returncode != 0
    assert named in result.stderr
    assert later not in " ".join(calls) + result.stdout
    assert _destroys(calls) == []


@pytest.mark.p1
@pytest.mark.covers("7.4:AC-2")
def test_an_older_record_does_not_stand_in_for_a_new_one(repo_root: Path, tmp_path: Path) -> None:
    result, _ = _demo(repo_root, tmp_path, seed=("20250101T000000Z-experiment-01OLD.jsonl",), STUB_NO_RECORD="redis")

    assert result.returncode != 0
    assert "expected exactly one new Experiment Record for redis" in result.stderr


@pytest.mark.p1
def test_the_estate_is_left_up_and_the_targets_are_the_normal_entries(repo_root: Path, tmp_path: Path) -> None:
    result, calls = _demo(repo_root, tmp_path)

    assert result.returncode == 0, result.stderr
    assert "target Components: " + " ".join(TARGETS) in result.stderr
    assert _destroys(calls) == []
