"""The PR workflow (`test.yml`) really enforces the checks the Ledger and the catalog rely on.

Static: it reads the YAML and runs nothing. The pytest tests that guard the ledger
(P0-002 history, schema drift, envelope validation) only protect `main` if the PR workflow
runs them with the history they need and lets any failure fail the job, so the wiring is
asserted here. Catalog validation (story 1.4) must fail CI on its own, not through the test job.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

WORKFLOW = ".github/workflows/test.yml"
SWALLOWED_FAILURE = re.compile(r"\|\|\s*(true|:|exit\s+0)\b|;\s*true\b|\bset\s+\+e\b")


@pytest.fixture
def workflow(repo_root: Path) -> dict:
    return yaml.safe_load((repo_root / WORKFLOW).read_text())


@pytest.fixture
def jobs(workflow: dict) -> dict:
    return workflow["jobs"]


def _runs(job: dict) -> list[str]:
    return [" ".join(step["run"].split()) for step in job["steps"] if "run" in step]


def _step_running(job: dict, needle: str) -> dict:
    [step] = [s for s in job["steps"] if needle in " ".join(s.get("run", "").split())]
    return step


def _checkout(job: dict) -> dict:
    [step] = [s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@")]
    return step


@pytest.mark.p1
def test_the_pr_workflow_runs_on_pull_requests(workflow: dict) -> None:
    triggers = workflow.get(True, workflow.get("on"))  # YAML 1.1 reads a bare `on` as True

    assert "pull_request" in triggers


@pytest.mark.p0
@pytest.mark.covers("2.4:AC-2")
def test_job_environment_does_not_use_the_runner_context(jobs: dict) -> None:
    """GitHub rejects the entire workflow if a job env references the runner context."""
    runner_expression = re.compile(r"\$\{\{[^}]*\brunner\s*(?:\.|\[)")
    invalid = [
        f"{job_id}.env.{name}"
        for job_id, job in jobs.items()
        for name, value in job.get("env", {}).items()
        if runner_expression.search(str(value))
    ]

    assert not invalid


@pytest.mark.p0
def test_the_test_job_runs_the_schema_drift_check(jobs: dict) -> None:
    """P2-006 through P0-002's job: `recoverable schemas --check` is a step of the pytest job."""
    check = _step_running(jobs["test"], "recoverable schemas --check")

    assert " ".join(check["run"].split()) == "uv run recoverable schemas --check"


@pytest.mark.covers("11.9:verify")
def test_the_test_job_runs_the_policy_tests_on_the_pull_requests_policies(jobs: dict) -> None:
    assert "conftest verify --policy policies" in _runs(jobs["test"])


@pytest.mark.p0
def test_the_history_test_runs_in_a_full_clone(jobs: dict) -> None:
    """The ledger guard reads `git log` and refuses shallow clones, so the checkout is not shallow."""
    job = jobs["test"]

    assert _checkout(job)["with"]["fetch-depth"] == 0
    # The same job selects the p0 tests that hold the history test, the envelope validation
    # and the schema files, first and fail-fast, then everything non-live.
    p0 = _step_running(job, 'pytest -m "p0 and not live and not graphdb"')
    assert " -x" in " " + p0["run"]
    assert job["steps"].index(p0) > job["steps"].index(_checkout(job))
    assert _runs(job).index(" ".join(p0["run"].split())) > _runs(job).index("uv run recoverable schemas --check")


@pytest.mark.p0
def test_any_failure_fails_the_job(jobs: dict, workflow: dict) -> None:
    job = jobs["test"]
    guarded = [
        _step_running(job, "recoverable schemas --check"),
        _step_running(job, 'pytest -m "p0 and not live and not graphdb"'),
        _step_running(job, 'pytest -m "not live and not graphdb"'),
    ]

    assert "continue-on-error" not in job
    assert all("continue-on-error" not in step for step in guarded)
    assert all("if" not in step for step in guarded)  # a conditional step can be skipped
    assert not [run for run in _runs(job) if SWALLOWED_FAILURE.search(run)]
    assert "continue-on-error" not in workflow
    assert "continue-on-error" not in workflow.get("defaults", {})


@pytest.mark.p0
def test_the_guard_tests_are_collected_by_the_pr_selection(repo_root: Path) -> None:
    """The p0 selection only enforces the guard if the guard tests carry the p0 marker."""
    guard = (repo_root / "tests/test_repo_guards.py").read_text()
    envelope = (repo_root / "tests/test_ledger_envelope.py").read_text()
    schemas = (repo_root / "tests/adapters/test_schema_files.py").read_text()

    assert re.search(
        r"^@pytest\.mark\.p0\n(?:@[^\n]+\n)*"
        r"def test_this_repository_never_rewrote_ledger_or_sli_history\(",
        guard,
        re.MULTILINE,
    )
    assert "pytestmark = pytest.mark.p0" in envelope
    assert "pytestmark = pytest.mark.p0" in schemas


@pytest.mark.p1
def test_catalog_validation_is_its_own_job(jobs: dict) -> None:
    """Story 1.4 AC-2: an invalid catalog fails CI independently of the pytest job."""
    validate = jobs["validate-catalog"]

    assert "uv run recoverable validate" in _runs(validate)
    assert not any("pytest" in run for run in _runs(validate))
    assert validate is not jobs["test"]
    # Independent: neither job waits on the other, so one cannot mask or skip the other.
    assert "needs" not in validate and "needs" not in jobs["test"]
    assert "continue-on-error" not in validate and "if" not in validate
    assert not [run for run in _runs(validate) if SWALLOWED_FAILURE.search(run)]
    assert not any("recoverable validate" in run for run in _runs(jobs["test"]))


@pytest.mark.p1
def test_the_workflow_validates_and_tests_the_estate_terraform(jobs: dict, repo_root: Path) -> None:
    """Stories 5.3 AC-1 and 6.4 AC-1: `terraform validate` and `terraform test` run in CI.

    `-backend=false` keeps the job off the shared state bucket, and the job holds no AWS access.
    """
    job = jobs["terraform"]
    runs = _runs(job)
    init, validate, test = (
        "terraform -chdir=infra/estate init -backend=false -input=false",
        "terraform -chdir=infra/estate validate",
        "terraform -chdir=infra/estate test",
    )

    commands = [" ".join(line.split()) for step in job["steps"] if "run" in step for line in step["run"].splitlines()]
    assert [c for c in commands if c.startswith("terraform")] == [init, validate, test]  # in this order
    assert any(s.get("uses", "").startswith("hashicorp/setup-terraform@") for s in job["steps"])
    assert not any(s.get("uses", "").startswith("aws-actions/") for s in job["steps"])
    assert "continue-on-error" not in job and not any("continue-on-error" in s or "if" in s for s in job["steps"])
    assert "needs" not in job and "permissions" not in job
    assert not [run for run in runs if SWALLOWED_FAILURE.search(run)]
    # The directory it validates holds the configuration and at least one `terraform test` file.
    assert (repo_root / "infra/estate/main.tf").is_file()
    assert list((repo_root / "infra/estate/tests").glob("*.tftest.hcl"))


@pytest.mark.p1
@pytest.mark.covers("1.6:AC-3")
def test_the_ledger_migration_tests_run_against_postgresql(jobs: dict, repo_root: Path) -> None:
    """Without the DSN, `tests/test_ledger_database.py` skips; CI must give it a database."""
    job = jobs["postgres"]
    assert job["services"]["postgres"]["image"] == "postgres:16"
    step = _step_running(job, "tests/test_ledger_database.py")
    assert step["env"]["RECOVERABLE_TEST_POSTGRES_DSN"].startswith("postgresql://postgres:test@127.0.0.1:5432/")
    assert "psycopg[binary]==3.3.9" in step["run"]
    assert "psycopg[binary]==3.3.9" in (repo_root / "sample-app/requirements.txt").read_text()
