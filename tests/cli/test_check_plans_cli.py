"""`recoverable check` from base and head plans: the same comment as from their graphs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.support import plans
from tests.support.github_replay import COMMENTS, Replay
from tests.support.policies import (
    policies_before_the_tier,
    policies_with_tier_data,
    policies_with_two_tier_policies,
    policies_without_the_tier_policy,
    promoted_policies,
)

ROOT = Path(__file__).resolve().parents[2]
ESTATE = ROOT / "tests/fixtures/estate"
OBSERVED = ESTATE / "observed.json"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
AS_OF = "2026-12-07T12:00:00Z"
MARKER = "<!-- recoverable:resilience-check -->"
# Pinned so a temp working directory still finds the SLO file, and the committed SLI points never add an Error budget section.
SLO_ARGS = ("--slos", str(ROOT / "slo/slos.yaml"), "--sli", str(ROOT / "tests/fixtures/no-such-sli-dir"))

pytestmark = pytest.mark.p1


def _main(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def _check(*args: str, cwd: Path = ROOT, catalog: Path = CATALOG) -> subprocess.CompletedProcess[str]:
    return _main(cwd, "check", "--ledger", str(LEDGER), "--catalog", str(catalog), "--as-of", AS_OF, *SLO_ARGS, *args)


def _head_plan(tmp_path: Path) -> Path:
    path = tmp_path / "head-plan.json"
    path.write_text(
        json.dumps(plans.with_config_svc(json.loads(plans.COMMITTED_PLAN.read_text(encoding="utf-8")))),
        encoding="utf-8",
    )
    return path


def _graph(tmp_path: Path, plan: Path, name: str) -> Path:
    """The graph `discover` writes for `plan`, for the comparison."""
    work = tmp_path / name
    work.mkdir()
    done = _main(
        work, "discover", "--plan", str(plan), "--observed", str(OBSERVED), "--catalog", str(CATALOG), "--as-of", AS_OF
    )
    assert done.returncode == 0, done.stderr
    return work / "state/graph.json"


def _from_plans(
    head: Path,
    base: Path = plans.COMMITTED_PLAN,
    observed: Path = OBSERVED,
    policies: Path | None = None,
    extra: tuple[str, ...] = (),
    **kwargs,
) -> subprocess.CompletedProcess[str]:
    extra = (*(("--policies", str(policies)) if policies else ()), *extra)
    return _check("--base-plan", str(base), "--head-plan", str(head), "--observed", str(observed), *extra, **kwargs)


@pytest.mark.covers("6.2:verify", "6.4:AC-2")
def test_plans_give_the_comment_that_their_graphs_give(tmp_path):
    head = _head_plan(tmp_path)
    from_plans = _from_plans(head)
    from_graphs = _check(
        "--base-graph",
        str(_graph(tmp_path, plans.COMMITTED_PLAN, "b")),
        "--head-graph",
        str(_graph(tmp_path, head, "h")),
    )

    assert from_plans.returncode == 0, from_plans.stderr
    # Plans add the Change Cost Forecast of the planned change after everything the graphs give.
    assert from_plans.stdout.startswith(from_graphs.stdout)
    assert from_plans.stdout.removeprefix(from_graphs.stdout).startswith("\n## Change Cost Forecast\n")
    assert "## Change Cost Forecast" not in from_graphs.stdout
    assert from_plans.stdout.startswith(f"{MARKER}\n")
    assert "- `config-svc`: `make-a-payment`, `view-balance`" in from_plans.stdout
    assert from_plans.stdout.count("```diff") == 2


@pytest.mark.covers("6.2:verify")
def test_identical_plans_say_there_is_no_change():
    result = _from_plans(plans.COMMITTED_PLAN)

    assert result.returncode == 0, result.stderr
    assert "No change" in result.stdout and "##" not in result.stdout


@pytest.mark.covers("6.2:verify")
def test_a_service_without_a_probe_or_tolerance_still_gets_its_comment(tmp_path):
    data = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    del data["services"]["view-balance"]["probe"]
    del data["services"]["make-a-payment"]["impact_tolerance"]
    catalog = tmp_path / "services.yaml"
    catalog.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = _from_plans(_head_plan(tmp_path), catalog=catalog)

    assert result.returncode == 0, result.stderr
    assert "- `config-svc`: `make-a-payment`, `view-balance`" in result.stdout
    assert result.stdout.count("```diff") == 2


def test_other_catalog_errors_still_stop_the_check(tmp_path):
    data = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    del data["services"]["view-balance"]["name"]
    catalog = tmp_path / "services.yaml"
    catalog.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = _from_plans(_head_plan(tmp_path), catalog=catalog)

    assert result.returncode == 1 and result.stdout == ""
    assert str(catalog) in result.stderr and "Traceback" not in result.stderr


@pytest.mark.parametrize("which", ["missing-plan", "bad-plan", "missing-observed", "bad-observed"])
def test_bad_input_names_the_path_exits_1_and_prints_nothing(tmp_path, which):
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid", encoding="utf-8")
    kwargs, culprit = {
        "missing-plan": ({"head": tmp_path / "nope.json"}, tmp_path / "nope.json"),
        "bad-plan": ({"head": bad}, bad),
        "missing-observed": (
            {"head": _head_plan(tmp_path), "observed": tmp_path / "nope.json"},
            tmp_path / "nope.json",
        ),
        "bad-observed": ({"head": _head_plan(tmp_path), "observed": bad}, bad),
    }[which]

    result = _from_plans(**kwargs)

    assert result.returncode == 1 and result.stdout == ""
    assert str(culprit) in result.stderr and "Traceback" not in result.stderr


def test_the_check_writes_no_file(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "templates").symlink_to(ROOT / "templates")
    (work / "policies").symlink_to(ROOT / "policies")

    result = _from_plans(_head_plan(tmp_path), cwd=work)

    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in work.iterdir()) == ["policies", "templates"]


def test_an_entry_point_missing_from_the_plans_blames_the_catalog(tmp_path):
    data = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    data["components"].append("elsewhere")
    data["services"]["view-balance"]["entry_point"] = "elsewhere"
    catalog = tmp_path / "services.yaml"
    catalog.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = _from_plans(_head_plan(tmp_path), catalog=catalog)

    assert result.returncode == 1 and result.stdout == ""
    assert str(catalog) in result.stderr and "Traceback" not in result.stderr


def _plan_with(tmp_path: Path, name: str, *, tags_all: dict | None) -> Path:
    """The committed plan plus one S3 bucket whose `tags_all` is `tags_all`, or with no such key when None."""
    document = plans.with_planned_resource(
        json.loads(plans.COMMITTED_PLAN.read_text(encoding="utf-8")), "aws_s3_bucket.stray", tags_all
    )
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.mark.covers("11.9:verify")
def test_the_base_policies_still_judge_a_head_that_deleted_policy_d(tmp_path):
    """The workflow's `--policies ../base/policies`: a head checkout without (d) cannot drop (d)'s finding."""
    checkout = tmp_path / "head"
    shutil.copytree(ROOT / "templates", checkout / "templates")
    shutil.copytree(ROOT / "policies", checkout / "policies")
    (checkout / "policies/demo_tag.rego").unlink()
    (checkout / "policies/demo_tag_test.rego").unlink()
    plan = _plan_with(tmp_path, "head.json", tags_all={"team": "x"})
    args = ("--base-plan", str(plans.COMMITTED_PLAN), "--head-plan", str(plan), "--observed", str(OBSERVED))

    own = _check(*args, cwd=checkout)
    base = _check(*args, "--policies", str(ROOT / "policies"), cwd=checkout)

    assert own.returncode == 0 and "demo-tag-missing" not in own.stdout, own.stderr
    assert base.returncode == 0, base.stderr
    assert (
        "- `demo-tag-missing` (advisory): planned resource aws_s3_bucket.stray has no recoverable:demo tag"
        in base.stdout
    )


def _post(head: Path, policies: Path, api: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_API_URL")}
    env.update(GITHUB_TOKEN="tok", GITHUB_API_URL=api)
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from recoverable.cli.main import main; main()",
            "check",
            "--ledger",
            str(LEDGER),
            "--catalog",
            str(CATALOG),
            "--as-of",
            AS_OF,
            "--base-plan",
            str(plans.COMMITTED_PLAN),
            "--head-plan",
            str(head),
            "--observed",
            str(OBSERVED),
            "--policies",
            str(policies),
            "--post-to",
            "octo/demo#7",
            *SLO_ARGS,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.covers("11.6:verify")
def test_a_gating_finding_exits_1_after_the_comment_is_posted_and_a_failed_upsert_still_exits_1(tmp_path):
    head = _plan_with(tmp_path, "head.json", tags_all={"team": "x"})
    copy = promoted_policies(tmp_path)
    list_url = f"{COMMENTS}?per_page=100"
    replay = Replay("", {("GET", list_url): ["list-empty"], ("POST", COMMENTS): ["create"]})
    server, api = replay.serve()
    try:
        posted = _post(head, copy, api)
    finally:
        server.shutdown()
    assert posted.returncode == 1 and "GATING" in posted.stdout
    assert replay.requests[-1][:2] == ("POST", COMMENTS) and replay.requests[-1][2] == {"body": posted.stdout}

    replay = Replay("", {("GET", list_url): ["forbidden"]})
    server, api = replay.serve()
    try:
        failed = _post(head, copy, api)
    finally:
        server.shutdown()
    assert failed.returncode == 1 and "403" in failed.stderr and "GATING" in failed.stdout


# The Change Cost Forecast section (story 14.1).


def _write(tmp_path: Path, name: str, document: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.mark.covers("14.1:AC-1")
def test_a_postgres_replace_ends_the_comment_with_a_high_forecast_after_the_comment_of_today(tmp_path):
    head = _write(tmp_path, "head.json", plans.with_postgres_replaced(plans.committed()))
    no_cost_model = ("--cost-model", str(tmp_path / "no-cost-model.yaml"))  # the tier alone, as in story 14.1

    shipped = _from_plans(head, policies=ROOT / "policies", extra=no_cost_model)
    old = _from_plans(head, policies=policies_before_the_tier(tmp_path), extra=no_cost_model)

    assert shipped.returncode == 0, shipped.stderr
    assert old.returncode == 0, old.stderr
    assert "Change Cost Forecast" not in old.stdout
    assert shipped.stdout.startswith(old.stdout)
    section = shipped.stdout.removeprefix(old.stdout)
    assert section.startswith("\n## Change Cost Forecast\n\n")
    assert "Change Risk Tier: **High**" in section
    assert section.endswith(
        "- `stateful-replace`: replace of stateful aws_db_instance.postgres on Component postgres\n"
    )


@pytest.mark.covers("14.1:verify")
@pytest.mark.parametrize("broken", [policies_without_the_tier_policy, policies_with_two_tier_policies])
def test_policies_that_give_other_than_one_tier_result_exit_1_naming_the_policies_and_print_nothing(tmp_path, broken):
    policies = broken(tmp_path)
    head = _write(tmp_path, "head.json", plans.with_postgres_replaced(plans.committed()))

    result = _from_plans(head, policies=policies)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{policies}: " in result.stderr and "change-risk-tier" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.covers("14.1:verify")
def test_unusable_tier_data_exits_1_naming_the_file(tmp_path):
    policies = tmp_path / "policies"
    shutil.copytree(ROOT / "policies", policies)
    data = policies / "change-risk-tier.yaml"
    data.write_text("version: 1\nstateful_types: aws_db_instance\n", encoding="utf-8")

    result = _from_plans(_write(tmp_path, "head.json", plans.committed()), policies=policies)

    assert result.returncode == 1 and result.stdout == ""
    assert str(data) in result.stderr and "Traceback" not in result.stderr


@pytest.mark.covers("14.2:verify")
def test_tier_data_without_points_for_a_signal_exits_1_naming_the_policies_and_prints_nothing(tmp_path):
    policies = policies_with_tier_data(tmp_path, lambda d: d["combine"]["points"].pop("large-change"))
    head = _write(tmp_path, "head.json", plans.with_postgres_replaced(plans.committed()))

    result = _from_plans(head, policies=policies)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{policies}: " in result.stderr and "change-risk-tier" in result.stderr
    assert "Traceback" not in result.stderr


# The Failure Scenario durations in the section (story 14.3).


@pytest.mark.covers("14.3:AC-3", "14.3:verify")
def test_a_postgres_replace_with_the_base_cost_model_adds_the_durations_after_the_tier(tmp_path):
    head = _write(tmp_path, "head.json", plans.with_postgres_replaced(plans.committed()))
    cost_model = ROOT / "cost-model.yaml"

    tier_only = _from_plans(head, extra=("--cost-model", str(tmp_path / "cost-model.yaml")))
    with_durations = _from_plans(head, extra=("--cost-model", str(cost_model)))

    assert tier_only.returncode == 0 and with_durations.returncode == 0, with_durations.stderr
    assert "Failure Scenario durations" not in tier_only.stdout
    assert with_durations.stdout.startswith(tier_only.stdout.removesuffix("\n"))
    added = with_durations.stdout.removeprefix(tier_only.stdout)
    assert added.startswith("\nFailure Scenario durations, each with its source:\n")
    rows = [line for line in added.splitlines() if line.startswith("| `")]
    assert [row.split(" | ")[:2] for row in rows] == [
        ["| `make-a-payment`", "`postgres`"],
        ["| `view-balance`", "`postgres`"],
    ]
    # full-coverage-one-failed's postgres record: 12 s, measured; likely and bad are assumed.
    assert all("12 s (measured, record `01M95KKAG0F1XT0RE00000000J`)" in row for row in rows)
    assert all(row.count("(assumed, ") == 2 for row in rows)
    assert "invented for a synthetic estate" in added.splitlines()[-1]


@pytest.mark.covers("14.3:verify")
def test_the_cost_model_flag_defaults_to_the_repo_cost_model(tmp_path):
    head = _write(tmp_path, "head.json", plans.with_postgres_replaced(plans.committed()))

    by_default = _from_plans(head)
    named = _from_plans(head, extra=("--cost-model", str(ROOT / "cost-model.yaml")))

    assert by_default.returncode == 0, by_default.stderr
    assert "Failure Scenario durations" in by_default.stdout and by_default.stdout == named.stdout


@pytest.mark.covers("14.3:verify")
def test_a_malformed_cost_model_exits_1_naming_it_and_prints_nothing(tmp_path):
    head = _write(tmp_path, "head.json", plans.with_postgres_replaced(plans.committed()))
    cost_model = tmp_path / "cost-model.yaml"
    cost_model.write_text("version: 1\nstatement: invented\ndurations: {alerting_delay_s: 5}\n", encoding="utf-8")

    result = _from_plans(head, extra=("--cost-model", str(cost_model)))

    assert result.returncode == 1 and result.stdout == ""
    assert f"{cost_model}: not valid cost model" in result.stderr and "Traceback" not in result.stderr
