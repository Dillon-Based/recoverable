"""The Resilience Check workflow, read as text: triggers, permissions, no secrets, pinning, inputs."""

from __future__ import annotations

import re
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


@pytest.mark.covers("6.3:AC-2")
def test_runs_only_on_pull_request_never_pull_request_target(lines):
    assert _child(lines, "on", 0).split() == ["pull_request:"]
    assert "pull_request_target" not in "\n".join(lines)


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


def test_plans_both_sides_in_parallel_with_no_backend_no_refresh_under_runner_temp(job):
    plan = next(s for s in _steps(job) if "-refresh=false" in s)
    # `init -backend=false` makes `plan` fail on the s3 backend, so a local-backend override stands in for it.
    assert "-backend=false" not in plan
    assert 'backend "local"' in plan and "backend_override.tf" in plan
    assert "-lock=false" in plan and "-input=false" in plan
    assert re.search(r"^\s*plan base &", plan, re.MULTILINE) and re.search(r"^\s*plan head &", plan, re.MULTILINE)
    assert plan.count("wait ") == 2
    assert '-out="$RUNNER_TEMP/' in plan and "-out=base" not in plan and "-out=head" not in plan


def test_provider_downloads_are_cached(job, text):
    assert any("actions/cache@" in s and "tf-plugin-cache" in s for s in _steps(job))
    assert "TF_PLUGIN_CACHE_DIR" in text


def test_check_gets_head_commit_time_and_the_base_ledger_and_observed(job):
    step = next(s for s in _steps(job) if "recoverable check" in s)
    assert "git -C head show -s --format=%cd" in step and "TZ=UTC" in step
    assert '--as-of "$as_of"' in step
    assert "--ledger ../base/evidence/ledger" in step
    assert "--observed ../base/state/observed.json" in step
    assert '--post-to "$REPOSITORY#$PULL_REQUEST"' in step
    assert "--base-plan" in step and "--head-plan" in step


@pytest.mark.covers("11.9:verify")
def test_the_check_takes_the_policies_from_the_base_never_the_head(job):
    step = next(s for s in _steps(job) if "recoverable check" in s)
    assert "--policies ../base/policies" in step
    assert step.index("cd head") < step.index("recoverable check")  # so ../base is the base checkout
    assert step.count("--policies") == 1 and "head/policies" not in step


@pytest.mark.covers("13.1:verify")
def test_the_check_takes_the_slos_and_sli_points_from_the_base_never_the_head(job):
    step = next(s for s in _steps(job) if "recoverable check" in s)
    assert "--slos ../base/slo/slos.yaml" in step and "--sli ../base/slo/sli" in step
    assert step.index("cd head") < step.index("recoverable check")  # so ../base is the base checkout
    assert step.count("--slos") == 1 and step.count("--sli ") == 1 and "head/slo" not in step


@pytest.mark.covers("14.3:verify")
def test_the_check_takes_the_cost_model_from_the_base_never_the_head(job):
    step = next(s for s in _steps(job) if "recoverable check" in s)
    assert "--cost-model ../base/cost-model.yaml" in step
    assert step.index("cd head") < step.index("recoverable check")  # so ../base is the base checkout
    assert step.count("--cost-model") == 1 and "head/cost-model" not in step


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
