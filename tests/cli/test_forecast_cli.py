"""`recoverable forecast`: one merge commit becomes one Change Forecast Record, or nothing."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from recoverable.adapters.conftest import ConftestEvaluator
from recoverable.adapters.ledger_store import load_records
from recoverable.cli.check import Plans, read_change
from recoverable.cli.inputs import FORECAST_INPUT_SET
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.check import assess
from tests.support import plans
from tests.support.base_dir import base_dir
from tests.support.git_repo import commit_all, git, init_repo
from tests.support.github_replay import Replay

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
AS_OF = "2026-12-07T12:00:00Z"
MERGE, PARENT = "a1" * 20, "b2" * 20
REPO = "/repos/octo/demo"
PULLS = f"{REPO}/commits/{MERGE}/pulls?per_page=100"
PARENT_PULLS = f"{REPO}/commits/{PARENT}/pulls?per_page=100"
COMMIT = f"{REPO}/commits/{MERGE}"
LABELS = f"{REPO}/issues/7/labels?per_page=100"
RUNS = f"{REPO}/actions/workflows/resilience-check.yml/runs?status=completed&branch=feature&per_page=100"
PR_COMMITS = f"{REPO}/pulls/7/commits?per_page=100"

pytestmark = [pytest.mark.p1, pytest.mark.covers("15.2:verify")]


def _routes(**overrides: list[str]) -> dict:
    routes = {
        ("GET", PULLS): ["pulls-merge"],
        ("GET", COMMIT): ["commit-merge"],
        ("GET", PARENT_PULLS): ["list-empty"],
        ("GET", LABELS): ["labels-page-one"],
        ("GET", LABELS + "&page=2"): ["labels-page-two"],
        ("GET", RUNS): ["runs-for-pull-request"],
        ("GET", PR_COMMITS): ["pull-commits"],
    }
    for key, names in overrides.items():
        routes[("GET", {"pulls": PULLS, "commit": COMMIT, "parent": PARENT_PULLS, "runs": RUNS}[key])] = names
    return routes


@pytest.fixture(scope="module")
def base(tmp_path_factory) -> Path:
    return base_dir(tmp_path_factory.mktemp("forecast"))


def scratch_checkout(parent: Path) -> Path:
    """A clone with its own bare `origin`, so the duplicate test never reaches a real remote."""
    origin = parent / "origin.git"
    origin.mkdir(parents=True)
    git(origin, "init", "--quiet", "--bare", "--initial-branch=main")
    checkout = init_repo(parent / "checkout")
    commit_all(checkout, "start")
    git(checkout, "remote", "add", "origin", str(origin))
    git(checkout, "push", "--quiet", "origin", "main")
    return checkout


def _write(tmp_path: Path, head: dict) -> tuple[Path, Path]:
    base_plan, head_plan = tmp_path / "base-plan.json", tmp_path / "head-plan.json"
    base_plan.write_text(json.dumps(plans.committed()), encoding="utf-8")
    head_plan.write_text(json.dumps(head), encoding="utf-8")
    return base_plan, head_plan


def _forecast(
    tmp_path: Path,
    base: Path,
    routes: dict,
    head: dict | None = None,
    *,
    token: str | None = "tok",
    as_of: str | None = AS_OF,
    extra: tuple[str, ...] = (),
    extra_env: dict[str, str] | None = None,
    remove_head_plan: bool = False,
    checkout: Path | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path, Replay]:
    head = plans.with_config_svc(plans.committed()) if head is None else head
    base_plan, head_plan = _write(tmp_path, head)
    ledger = tmp_path / "out"
    if remove_head_plan:
        head_plan.unlink()
    replay = Replay("", routes)
    server, api = replay.serve()
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_API_URL", "GITHUB_REPOSITORY")}
    env |= {"GITHUB_API_URL": api, **(extra_env or {})}
    if token:
        env["GITHUB_TOKEN"] = token
    argv = ["--merge-commit", MERGE, "--base-plan", str(base_plan), "--head-plan", str(head_plan)]
    argv += ["--catalog", str(CATALOG), "--base", str(base), "--ledger-out", str(ledger), *extra]
    argv += ["--checkout", str(checkout or scratch_checkout(tmp_path / "git"))]
    if as_of:
        argv += ["--as-of", as_of]
    try:
        done = subprocess.run(
            [sys.executable, "-c", "from recoverable.cli.main import main; main()", "forecast", *argv],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=env,
        )
    finally:
        server.shutdown()
    return done, ledger, replay


def _repo(*extra: str) -> tuple[str, ...]:
    return ("--repo", "octo/demo", *extra)


def _only_record(ledger: Path):
    records = load_records(ledger)
    assert len(records) == 1
    return records[0]


@pytest.mark.covers("15.2:AC-1", "15.2:AC-3", "15.2:AC-4")
def test_a_merge_with_a_component_change_writes_one_record_the_check_agrees_with(tmp_path, base):
    head = plans.with_config_svc(plans.committed())
    done, ledger, replay = _forecast(tmp_path, base, _routes(), head, extra=_repo())
    assert done.returncode == 0, done.stderr
    record = _only_record(ledger)
    assert record.kind == "forecast"
    body = record.body
    labels = list(body.labels)
    assert labels and "rollback-tested" in labels
    assert (body.pr, body.base_commit, body.merge_commit) == (7, PARENT, MERGE)
    assert body.checked_head == "22" * 20  # the latest run of pull request 7 by updated_at
    assert body.as_of == datetime(2026, 12, 7, 12, tzinfo=UTC)
    expected = _check_forecast(base, head, tmp_path / "check", labels)
    assert canonical_json_bytes(body.forecast.model_dump(mode="json")) == canonical_json_bytes(
        expected.model_dump(mode="json")
    )
    wanted = {}
    for name in FORECAST_INPUT_SET:
        root = base / name
        for file in [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file()):
            wanted[file.relative_to(base).as_posix()] = _git_hash(file)
    assert body.input_versions == wanted
    assert list(record.controls) == ["nist-csf-2.0:ID.RA-07"]  # the Control Map's link for the forecast kind
    assert "ID.RA-07" in done.stdout
    assert all(token == "Bearer tok" for token in replay.tokens)


def _check_forecast(base: Path, head: dict, work: Path, labels: list[str]):
    """The Forecast `check` gives for the same plans, base and labels."""
    work.mkdir()
    base_plan, head_plan = _write(work, head)
    as_of = datetime(2026, 12, 7, 12, tzinfo=UTC)
    read = read_change(Plans(base_plan, head_plan), CATALOG, base, as_of, ROOT / "templates/runbook")
    inputs = read.inputs
    return assess(
        read.base_graph,
        read.head_graph,
        inputs.incomplete_catalog,
        ConftestEvaluator(inputs.policies),
        as_of=as_of,
        templates=inputs.runbook_templates,
        records=inputs.records,
        planned_resources=read.resources,
        base_planned=read.base_values,
        head_planned=read.head_values,
        tier_data=inputs.tier_data,
        cost_model=inputs.cost_model,
        base_catalog=inputs.base_catalog,
        labels=labels,
    ).forecast


def _git_hash(path: Path) -> str:
    return subprocess.run(["git", "hash-object", str(path)], capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.covers("15.2:AC-3")
def test_without_a_completed_check_run_checked_head_is_null(tmp_path, base):
    done, ledger, _ = _forecast(tmp_path, base, _routes(runs=["runs-empty"]), extra=_repo())
    assert done.returncode == 0, done.stderr
    assert _only_record(ledger).body.checked_head is None


@pytest.mark.parametrize(
    ("override", "says"),
    [
        ({"pulls": ["list-empty"]}, "not the merge commit of a pull request"),
        ({"pulls": ["pulls-other-merge"]}, "not the merge commit of a pull request"),
        ({"pulls": ["pulls-unmerged"]}, "not the merge commit of a pull request"),
    ],
    ids=["no-pull-request", "another-merge-commit", "not-merged"],
)
@pytest.mark.covers("15.2:AC-2")
def test_a_commit_that_is_not_a_pull_request_merge_writes_nothing(tmp_path, base, override, says):
    done, ledger, replay = _forecast(tmp_path, base, _routes(**override), extra=_repo())
    assert done.returncode == 0, done.stderr
    assert says in done.stdout
    assert not ledger.exists()
    assert not any("/labels" in target for _, target, _ in replay.requests)


@pytest.mark.covers("15.2:AC-2")
def test_a_platform_only_change_has_no_forecast_and_writes_nothing(tmp_path, base):
    head = plans.with_platform_change(plans.committed())
    done, ledger, _ = _forecast(tmp_path, base, _routes(), head, extra=_repo())
    assert done.returncode == 0, done.stderr
    assert "no Forecast" in done.stdout
    assert not ledger.exists()


def test_one_commit_of_a_rebase_merge_warns_and_writes_nothing(tmp_path, base):
    done, ledger, _ = _forecast(tmp_path, base, _routes(parent=["pulls-rebased-parent"]), extra=_repo())
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith(f"::warning::{MERGE}") and "octo/demo#7" in done.stdout
    assert not ledger.exists()


def test_the_repository_comes_from_the_environment(tmp_path, base):
    done, ledger, _ = _forecast(tmp_path, base, _routes(), extra_env={"GITHUB_REPOSITORY": "octo/demo"})
    assert done.returncode == 0, done.stderr
    assert _only_record(ledger).body.pr == 7


def test_no_repository_exits_1_before_any_call(tmp_path, base):
    done, ledger, replay = _forecast(tmp_path, base, _routes())
    assert done.returncode == 1 and "--repo" in done.stderr
    assert not ledger.exists() and replay.requests == []


@pytest.mark.covers("15.2:AC-5")
def test_a_missing_as_of_is_a_usage_error(tmp_path, base):
    done, ledger, replay = _forecast(tmp_path, base, _routes(), as_of=None, extra=_repo())
    assert done.returncode == 2 and "--as-of" in done.stderr
    assert not ledger.exists() and replay.requests == []


@pytest.mark.parametrize(
    ("kwargs", "routes", "says"),
    [
        ({"token": None}, {}, "GITHUB_TOKEN is not set"),
        ({}, {("GET", PULLS): ["forbidden"]}, "could not read octo/demo from the API"),
        ({}, {("GET", PULLS): ["pulls-merge"], ("GET", COMMIT): ["commit-no-parent"]}, "no parent"),
    ],
    ids=["no-token", "api-failure", "no-parent"],
)
def test_a_missing_token_or_an_api_failure_writes_nothing_and_exits_1(tmp_path, base, kwargs, routes, says):
    done, ledger, _ = _forecast(tmp_path, base, routes, extra=_repo(), **kwargs)
    assert done.returncode == 1 and says in done.stderr
    assert not ledger.exists()


def test_an_unusable_head_plan_exits_1_naming_it_and_writes_nothing(tmp_path, base):
    done, ledger, _ = _forecast(tmp_path, base, _routes(), extra=_repo(), remove_head_plan=True)
    assert done.returncode == 1 and "head-plan.json" in done.stderr
    assert not ledger.exists()
