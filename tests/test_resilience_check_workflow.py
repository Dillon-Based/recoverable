"""The Resilience Check workflow, read as text: triggers, permissions, no secrets, pinning, inputs."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.test_workflows import _child, _jobs, _steps, workflow_violations

pytestmark = pytest.mark.p1


@pytest.fixture
def text(repo_root: Path) -> str:
    return (repo_root / ".github/workflows/resilience-check.yml").read_text()


@pytest.fixture
def lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line and not line.lstrip().startswith("#")]


@pytest.fixture
def job(lines: list[str]) -> list[str]:
    jobs = _jobs(lines)
    assert list(jobs) == ["check"]
    return jobs["check"]


@pytest.mark.covers("6.3:AC-2", "14.6:verify")
def test_runs_only_on_pull_request_never_pull_request_target(lines):
    assert _child(lines, "on", 0).split() == [
        "pull_request:",
        "types:",
        "[opened,",
        "synchronize,",
        "reopened,",
        "labeled,",
        "unlabeled]",
    ]
    assert "pull_request_target" not in "\n".join(lines)


@pytest.mark.covers("14.6:verify")
def test_labels_come_from_the_api_never_the_event_payload(lines):
    body = "\n".join(lines)
    assert "pull_request.labels" not in body
    assert not re.search(r"event\.\S*labels", body)


@pytest.mark.covers("6.3:AC-2")
def test_asks_for_exactly_three_permissions(lines, job):
    assert _child(lines, "permissions", 0).strip() == "{}"
    granted = [line.strip() for line in _child(job, "permissions", 4).splitlines() if line.strip()]
    assert sorted(granted) == ["contents: read", "id-token: write", "pull-requests: write"]


@pytest.mark.covers("6.3:AC-2")
def test_uses_no_secrets_and_posts_with_the_run_token(text):
    assert "secrets." not in text
    assert "GITHUB_TOKEN: ${{ github.token }}" in text


@pytest.mark.covers("6.3:AC-2")
def test_every_action_is_pinned_and_passes_the_oidc_checks(text):
    refs = re.findall(r"^\s*(?:- )?uses:\s*(\S+)", text, re.MULTILINE)
    assert refs and all(re.search(r"@[0-9a-f]{40}$", ref) for ref in refs)
    assert workflow_violations("resilience-check.yml", text) == []


@pytest.mark.covers("6.3:AC-2")
def test_skips_forks_and_takes_the_role_from_the_variable(job, text):
    assert _child(job, "if", 4).strip() == (
        "github.event.pull_request.head.repo.full_name == github.repository && github.actor != 'dependabot[bot]'"
    )
    assert re.search(r"role-to-assume:\s*\$\{\{\s*vars\.AWS_CHECK_ROLE_ARN\s*\}\}", text)


def test_checks_out_base_and_head_without_credentials(job):
    checkouts = [s for s in _steps(job) if "actions/checkout@" in s]
    assert len(checkouts) == 2
    assert all("persist-credentials: false" in s for s in checkouts)
    assert "pull_request.base.sha" in checkouts[0] and "pull_request.head.sha" in checkouts[1]


@pytest.mark.parametrize("expected", ["head", "base"])
def test_check_uses_shared_planner(job, tmp_path, expected):
    step = next(s for s in _steps(job) if "plan-change.sh" in s)
    for side in ("base", "head"):
        script = tmp_path / side / "scripts/plan-change.sh"
        script.parent.mkdir(parents=True)
        if side == "base" or expected == "head":
            script.write_text(f'#!/bin/bash\necho {side} "$@"\n')
            script.chmod(0o755)
    result = subprocess.check_output(
        ["bash", "-ec", step.split("run: |", 1)[1]],
        cwd=tmp_path,
        env=dict(os.environ, RUNNER_TEMP=str(tmp_path)),
        text=True,
    )
    assert result.strip() == f"{expected} base head {tmp_path}/plans"


def test_provider_downloads_are_cached(job, text):
    assert any("actions/cache@" in s and "tf-plugin-cache" in s for s in _steps(job))
    assert "TF_PLUGIN_CACHE_DIR" in text


def test_check_gets_head_commit_time_and_the_base_checkout(job):
    step = next(s for s in _steps(job) if "recoverable check" in s)
    assert "git -C head show -s --format=%cd" in step and "TZ=UTC" in step
    assert '--as-of "$as_of"' in step
    assert "--base ../base" in step
    assert '--post-to "$REPOSITORY#$PULL_REQUEST"' in step
    assert "--base-plan" in step and "--head-plan" in step


@pytest.mark.covers("11.9:verify", "13.1:verify", "14.3:verify", "14.4:verify")
def test_everything_that_judges_the_pull_request_comes_from_the_base_never_the_head(job):
    step = next(s for s in _steps(job) if "recoverable check" in s)
    # The Policies, SLOs, SLI points, cost model, ledger, observed edges and Impact Tolerances all resolve under it.
    assert re.findall(r"--base (\S+)", step) == ["../base"]
    assert step.index("cd head") < step.index("recoverable check")  # so ../base is the base checkout
    # No flag can point one of them at another commit; the head's Catalog is the default `services.yaml`.
    for flag in ("--ledger", "--policies", "--slos", "--sli", "--cost-model", "--observed", "--catalog"):
        assert flag not in step
    assert "head/policies" not in step and "head/slo" not in step and "head/cost-model" not in step


def test_the_check_writes_nothing_into_the_checkout(text):
    assert 'echo "UV_PROJECT_ENVIRONMENT=$RUNNER_TEMP/venv" >> "$GITHUB_ENV"' in text
    assert 'PYTHONDONTWRITEBYTECODE: "1"' in text


def test_job_level_env_does_not_use_the_runner_context(job):
    # GitHub rejects the whole file: "Unrecognized named-value: 'runner'" (job-level env has no runner context).
    env = _child(job, "env", 4)
    assert "runner." not in env


@pytest.mark.covers("11.1:verify")
def test_conftest_install_precedes_the_check_pinned_and_verified(job):
    steps = _steps(job)
    install = next(i for i, s in enumerate(steps) if "0.71.1" in s and "conftest" in s.lower())
    check = next(i for i, s in enumerate(steps) if "recoverable check" in s)
    assert install < check
    assert "sha256sum --check" in steps[install] and re.search(r"CONFTEST_SHA256: [0-9a-f]{64}", steps[install])


@pytest.mark.parametrize(
    ("fail", "planned"),
    [("", ["base", "head"]), ("base", ["head"]), ("head", ["base"])],
    ids=["both-plan", "base-fails", "head-fails"],
)
def test_planner(repo_root, tmp_path, fail, planned):
    for side in ("base", "head"):
        (tmp_path / side / "infra/estate").mkdir(parents=True)
    stub = tmp_path / "terraform"
    stub.write_text(r"""#!/usr/bin/env bash
set -eu
dir=${1#-chdir=}
side=${dir%%/*}
[[ "$TF_PLUGIN_CACHE_DIR" = "$PWD/cache" && -d cache ]] || exit 1
[[ "$TF_DATA_DIR" = "$PWD"/out/terraform.*/"$side" ]] || exit 1
grep -q 'backend "local"' "$dir/backend_override.tf"
grep -Fq "path = \"$TF_DATA_DIR.tfstate\"" "$dir/backend_override.tf"
[[ ! -e "$TF_DATA_DIR.tfstate" ]] || exit 1
case $2 in
  init)
    mkdir cache/lock
    touch "$side.init"
    rmdir cache/lock ;;
  plan)
    [[ -e base.init && -e head.init ]] || exit 1
    [[ "$*" = *"plan -lock=false -refresh=false -input=false -out=$TF_DATA_DIR.tfplan" ]] || exit 1
    touch "$side.plan"
    for i in {1..100}; do
      [[ -e base.plan && -e head.plan ]] && break
      sleep .02
    done
    [[ -e base.plan && -e head.plan && "$side" != "$FAIL" ]] || exit 1
    touch "$TF_DATA_DIR.tfplan" ;;
  show)
    [[ "$3" = -json && -e "$4" ]] || exit 1
    echo "$side" ;;
  *) exit 1 ;;
esac
""")
    stub.chmod(0o755)
    result = subprocess.run(
        [repo_root / "scripts/plan-change.sh", "base", "head", "out"],
        cwd=tmp_path,
        env=dict(
            os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", TF_PLUGIN_CACHE_DIR=str(tmp_path / "cache"), FAIL=fail
        ),
    )
    assert bool(result.returncode) == bool(fail)
    # A side whose plan failed leaves no plan JSON at all.
    written = {path.stem: path.read_text().strip() for path in (tmp_path / "out").glob("*.json")}
    assert written == {side: side for side in planned}
