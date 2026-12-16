"""`recoverable check` from base and head plans: the same comment as from their graphs."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.support import plans
from tests.support.base_dir import base_dir
from tests.support.github_replay import COMMENTS, LABELS, Replay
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
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
AS_OF = "2026-12-07T12:00:00Z"
MARKER = "<!-- recoverable:resilience-check -->"
# A run without --post-to has no labels, so a High forecast section ends with every control the tier expects (14.6).
HIGH_CONTROLS = (
    "\nExpected controls (advisory):\n\n"
    "- `tier-control-canary` (advisory): Change Risk Tier high expects a canary: "
    "add the `canary` label to the pull request once it has one\n"
    "- `tier-control-deploy-window` (advisory): Change Risk Tier high expects a staffed deploy window: "
    "add the `deploy-window` label to the pull request once it has one\n"
    "- `tier-control-rollback-tested` (advisory): Change Risk Tier high expects a tested rollback: "
    "add the `rollback-tested` label to the pull request once it has one\n"
)

pytestmark = pytest.mark.p1


def _main(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


DEFAULT_BASE = Path()


@pytest.fixture(scope="module")
def shared_base(tmp_path_factory) -> Path:
    """The base checkout most runs share; a test that needs another builds its own with `base_dir`."""
    return base_dir(tmp_path_factory.mktemp("shared"))


@pytest.fixture(autouse=True)
def _default_base(shared_base, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "DEFAULT_BASE", shared_base)


def _check(
    *args: str, cwd: Path = ROOT, catalog: Path = CATALOG, base: Path | None = None
) -> subprocess.CompletedProcess[str]:
    base_args = ("--base", str(base or DEFAULT_BASE))
    return _main(cwd, "check", "--catalog", str(catalog), "--as-of", AS_OF, *base_args, *args)


def _head_plan(tmp_path: Path) -> Path:
    return plans.write(tmp_path / "head-plan.json", plans.with_config_svc(plans.committed()))


def _graph(tmp_path: Path, plan: Path, name: str) -> Path:
    """The graph `discover` writes for `plan`, for the comparison."""
    work = tmp_path / name
    work.mkdir()
    done = _main(
        work, "discover", "--plan", str(plan), "--observed", str(OBSERVED), "--catalog", str(CATALOG), "--as-of", AS_OF
    )
    assert done.returncode == 0, done.stderr
    return work / "state/graph.json"


def _from_plans(head: Path, plan: Path = plans.COMMITTED_PLAN, **kwargs) -> subprocess.CompletedProcess[str]:
    return _check("--base-plan", str(plan), "--head-plan", str(head), **kwargs)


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
    observed = {"missing-observed": None, "bad-observed": bad}.get(which, OBSERVED)
    base = base_dir(tmp_path, observed=observed)
    head = {"missing-plan": tmp_path / "nope.json", "bad-plan": bad}.get(which) or _head_plan(tmp_path)
    culprit = base / "state/observed.json" if which.endswith("observed") else head

    result = _from_plans(head, base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{culprit}: " in result.stderr and "Traceback" not in result.stderr


@pytest.mark.covers("14.4:verify")
@pytest.mark.parametrize("missing", ["services.yaml", "slo/slos.yaml"])
def test_a_base_without_its_catalog_or_slo_file_exits_1_naming_it(tmp_path, missing):
    base = base_dir(tmp_path)
    (base / missing).unlink()

    result = _from_plans(_head_plan(tmp_path), base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{base / missing}: " in result.stderr and "Traceback" not in result.stderr


@pytest.mark.covers("14.4:verify")
def test_graphs_need_no_observed_edges_in_the_base(tmp_path):
    graphs = ("--base-graph", str(_graph(tmp_path, plans.COMMITTED_PLAN, "b")))
    graphs += ("--head-graph", str(_graph(tmp_path, _head_plan(tmp_path), "h")))

    with_edges = _check(*graphs)
    without = _check(*graphs, base=base_dir(tmp_path, observed=None))

    assert without.returncode == 0, without.stderr
    assert without.stdout == with_edges.stdout and "## " in without.stdout


def test_the_check_writes_no_file(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "templates").symlink_to(ROOT / "templates")
    (work / "policies").symlink_to(ROOT / "policies")

    base = base_dir(tmp_path)
    before = sorted(base.rglob("*"))

    result = _from_plans(_head_plan(tmp_path), cwd=work, base=base)

    assert result.returncode == 0, result.stderr
    assert sorted(base.rglob("*")) == before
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


@pytest.mark.covers("11.9:verify")
def test_the_base_policies_still_judge_a_head_that_deleted_policy_d(tmp_path):
    """The workflow's `--base ../base`: a head checkout without (d) cannot drop (d)'s finding."""
    checkout = base_dir(tmp_path, name="head")
    shutil.copytree(ROOT / "templates", checkout / "templates")
    (checkout / "policies/demo_tag.rego").unlink()
    (checkout / "policies/demo_tag_test.rego").unlink()
    plan = plans.write(tmp_path / "head.json", plans.with_stray_bucket(plans.committed(), {"team": "x"}))

    own = _from_plans(plan, cwd=checkout, base=Path())
    base = _from_plans(plan, cwd=checkout)

    assert own.returncode == 0 and "demo-tag-missing" not in own.stdout, own.stderr
    assert base.returncode == 0, base.stderr
    assert (
        "- `demo-tag-missing` (advisory): planned resource aws_s3_bucket.stray has no recoverable:demo tag"
        in base.stdout
    )


LABELS_LIST = f"{LABELS}?per_page=100"


def _post(head: Path, base: Path, api: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_API_URL")}
    env.update(GITHUB_TOKEN="tok", GITHUB_API_URL=api)
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from recoverable.cli.main import main; main()",
            "check",
            "--catalog",
            str(CATALOG),
            "--as-of",
            AS_OF,
            "--base-plan",
            str(plans.COMMITTED_PLAN),
            "--head-plan",
            str(head),
            "--base",
            str(base),
            "--post-to",
            "octo/demo#7",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.covers("11.6:verify")
def test_a_gating_finding_exits_1_after_the_comment_is_posted_and_a_failed_upsert_still_exits_1(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_stray_bucket(plans.committed(), {"team": "x"}))
    copy = base_dir(tmp_path, policies=promoted_policies(tmp_path))
    list_url = f"{COMMENTS}?per_page=100"
    labels = ("GET", LABELS_LIST)
    replay = Replay("", {labels: ["list-empty"], ("GET", list_url): ["list-empty"], ("POST", COMMENTS): ["create"]})
    server, api = replay.serve()
    try:
        posted = _post(head, copy, api)
    finally:
        server.shutdown()
    assert posted.returncode == 1 and "GATING" in posted.stdout
    assert replay.requests[-1][:2] == ("POST", COMMENTS) and replay.requests[-1][2] == {"body": posted.stdout}

    replay = Replay("", {labels: ["list-empty"], ("GET", list_url): ["forbidden"]})
    server, api = replay.serve()
    try:
        failed = _post(head, copy, api)
    finally:
        server.shutdown()
    assert failed.returncode == 1 and "403" in failed.stderr and "GATING" in failed.stdout


# The Change Cost Forecast section (story 14.1).


@pytest.mark.covers("14.1:AC-1")
def test_a_postgres_replace_ends_the_comment_with_a_high_forecast_after_the_comment_of_today(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))
    # Without a cost model the forecast holds the tier alone, as in story 14.1.
    shipped = _from_plans(head, base=base_dir(tmp_path, cost_model=None))
    old = _from_plans(
        head, base=base_dir(tmp_path, name="old", cost_model=None, policies=policies_before_the_tier(tmp_path))
    )

    assert shipped.returncode == 0, shipped.stderr
    assert old.returncode == 0, old.stderr
    assert "Change Cost Forecast" not in old.stdout
    assert shipped.stdout.startswith(old.stdout)
    section = shipped.stdout.removeprefix(old.stdout)
    assert section.startswith("\n## Change Cost Forecast\n\n")
    assert "Change Risk Tier: **High**" in section
    assert section.endswith(
        "- `stateful-replace`: replace of stateful aws_db_instance.postgres on Component postgres\n" + HIGH_CONTROLS
    )


@pytest.mark.covers("14.1:verify")
@pytest.mark.parametrize("broken", [policies_without_the_tier_policy, policies_with_two_tier_policies])
def test_policies_that_give_other_than_one_tier_result_exit_1_naming_the_policies_and_print_nothing(tmp_path, broken):
    base = base_dir(tmp_path, policies=broken(tmp_path))
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))

    result = _from_plans(head, base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{base / 'policies'}: " in result.stderr and "change-risk-tier" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.covers("14.1:verify")
def test_unusable_tier_data_exits_1_naming_the_file(tmp_path):
    base = base_dir(tmp_path)
    data = base / "policies/change-risk-tier.yaml"
    data.write_text("version: 1\nstateful_types: aws_db_instance\n", encoding="utf-8")

    result = _from_plans(plans.write(tmp_path / "head.json", plans.committed()), base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert str(data) in result.stderr and "Traceback" not in result.stderr


@pytest.mark.covers("14.2:verify")
def test_tier_data_without_points_for_a_signal_exits_1_naming_the_policies_and_prints_nothing(tmp_path):
    policies = policies_with_tier_data(tmp_path, lambda d: d["combine"]["points"].pop("large-change"))
    base = base_dir(tmp_path, policies=policies)
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))

    result = _from_plans(head, base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{base / 'policies'}: " in result.stderr and "change-risk-tier" in result.stderr
    assert "Traceback" not in result.stderr


# The Failure Scenario durations in the section (story 14.3).


@pytest.mark.covers("14.3:AC-3", "14.3:verify")
def test_a_postgres_replace_with_the_base_cost_model_adds_the_durations_after_the_tier(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))

    tier_only = _from_plans(head, base=base_dir(tmp_path, name="no-cost-model", cost_model=None))
    with_durations = _from_plans(head)

    assert tier_only.returncode == 0 and with_durations.returncode == 0, with_durations.stderr
    assert "Failure Scenario durations" not in tier_only.stdout
    assert "Minutes beyond Impact Tolerance" not in tier_only.stdout and "Unpriced" not in tier_only.stdout
    assert tier_only.stdout.endswith(HIGH_CONTROLS) and with_durations.stdout.endswith(HIGH_CONTROLS)
    tier = tier_only.stdout.removesuffix(HIGH_CONTROLS)
    assert with_durations.stdout.startswith(tier.removesuffix("\n"))
    added = with_durations.stdout.removeprefix(tier)
    assert added.startswith("\nFailure Scenario durations, each with its source:\n")
    durations = added.split("Minutes beyond Impact Tolerance")[0]
    rows = [line for line in durations.splitlines() if line.startswith("| `")]
    assert [row.split(" | ")[:2] for row in rows] == [
        ["| `make-a-payment`", "`postgres`"],
        ["| `view-balance`", "`postgres`"],
    ]
    # full-coverage-one-failed's postgres record: 12 s, measured; likely and bad are assumed.
    assert all("12 s (measured, record `01M95KKAG0F1XT0RE00000000J`)" in row for row in rows)
    assert all(row.count("(assumed, ") == 2 for row in rows)
    assert "invented for a synthetic estate" in durations


@pytest.mark.covers("14.3:verify", "14.4:verify")
def test_the_base_flag_defaults_to_the_working_directory(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))
    args = ("--catalog", str(CATALOG), "--as-of", AS_OF, "--base-plan", str(plans.COMMITTED_PLAN))
    args += ("--head-plan", str(head))

    by_default = _main(ROOT, "check", *args)
    named = _main(ROOT, "check", *args, "--base", str(ROOT))

    assert by_default.returncode == 0, by_default.stderr
    assert "Failure Scenario durations" in by_default.stdout and by_default.stdout == named.stdout


@pytest.mark.covers("14.3:verify")
def test_a_malformed_cost_model_exits_1_naming_it_and_prints_nothing(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))
    base = base_dir(tmp_path)
    cost_model = base / "cost-model.yaml"
    cost_model.write_text("version: 1\nstatement: invented\ndurations: {alerting_delay_s: 5}\n", encoding="utf-8")

    result = _from_plans(head, base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{cost_model}: not valid cost model" in result.stderr and "Traceback" not in result.stderr


# Minutes beyond Impact Tolerance, from the base `services.yaml` (story 14.4).

FIFTY = ROOT / "services.yaml"  # both Business Services have a 50 s Impact Tolerance
FLAGS = "Unpriced, so in no figure here: churn, regulatory exposure, partner impact, opportunity, human cost.\n"


def _catalog_file(tmp_path: Path, name: str, edit) -> Path:
    data = yaml.safe_load(FIFTY.read_text(encoding="utf-8"))
    edit(data["services"])
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _breach_rows(result: subprocess.CompletedProcess[str]) -> list[str]:
    table = result.stdout.split("Minutes beyond Impact Tolerance")[1]
    return [line for line in table.splitlines() if line.startswith("| `")]


@pytest.mark.covers("14.4:AC-1", "14.4:verify")
def test_a_bad_scenario_beyond_tolerance_shows_the_minutes_for_each_business_service_and_every_flag(tmp_path):
    base = base_dir(tmp_path, catalog=FIFTY)

    result = _from_plans(_head_plan(tmp_path), base=base, catalog=FIFTY)

    assert result.returncode == 0, result.stderr
    # config-svc is Untested and unanchored: contained 30-600 s, likely 91-421 s, bad 3-6 x 2 x 50 s.
    cells = "50 s | 0\u20139.2 min (unmeasured) | 0.7\u20136.2 min (assumed) | 4.2\u20139.2 min (assumed) |"
    assert _breach_rows(result) == [
        f"| `make-a-payment` | `config-svc` | {cells}",
        f"| `view-balance` | `config-svc` | {cells}",
    ]
    assert result.stdout.endswith(FLAGS + HIGH_CONTROLS)


def _section(result: subprocess.CompletedProcess[str]) -> str:
    assert result.returncode == 0, result.stderr
    return result.stdout.split("## Change Cost Forecast")[1]


@pytest.mark.covers("14.4:verify")
def test_a_head_that_raises_its_tolerance_is_still_measured_against_the_base(tmp_path):
    base = base_dir(tmp_path, catalog=FIFTY)

    def raise_tolerances(services: dict) -> None:
        for service in services.values():
            service["impact_tolerance"]["seconds"] = 500

    raised = _catalog_file(tmp_path, "raised.yaml", raise_tolerances)
    head = _head_plan(tmp_path)

    loose = _section(_from_plans(head, base=base, catalog=raised))

    assert loose == _section(_from_plans(head, base=base, catalog=FIFTY))
    assert "| 50 s |" in loose and "4.2\u20139.2 min" in loose


@pytest.mark.covers("14.4:AC-2", "14.4:verify")
@pytest.mark.parametrize("how", ["added-by-the-pr", "no-tolerance-in-the-base"])
def test_a_business_service_with_no_base_tolerance_is_labelled_and_exits_0(tmp_path, how):
    def add(services: dict) -> None:
        services["check-credit"] = {**services["view-balance"], "name": "Check credit"}

    if how == "added-by-the-pr":
        service, base_catalog, head_catalog = "check-credit", FIFTY, _catalog_file(tmp_path, "head.yaml", add)
    else:
        service, head_catalog = "view-balance", FIFTY
        base_catalog = _catalog_file(tmp_path, "old.yaml", lambda s: s["view-balance"].pop("impact_tolerance"))

    result = _from_plans(_head_plan(tmp_path), base=base_dir(tmp_path, catalog=base_catalog), catalog=head_catalog)

    assert result.returncode == 0, result.stderr
    rows = {row.split("`")[1]: row for row in _breach_rows(result)}
    none = "no base Impact Tolerance | no base Impact Tolerance | no base Impact Tolerance |"
    assert rows[service] == f"| `{service}` | `config-svc` | none | {none}"
    assert "| 50 s |" in rows["make-a-payment"]


# Cost at Risk (story 14.5).

MONEY = re.compile(r"USD [\d,]+\.\d\d\u2013[\d,]+\.\d\d \((assumed|unmeasured)\)")


def _unpriced_cost_model(tmp_path: Path) -> Path:
    """The repo cost model as a base from before `pricing` has it."""
    path = tmp_path / "unpriced.yaml"
    path.write_text((ROOT / "cost-model.yaml").read_text(encoding="utf-8").split("\npricing:\n")[0], encoding="utf-8")
    return path


@pytest.mark.covers("14.5:AC-2")
def test_the_shipped_cost_model_prints_every_money_figure_labelled_beside_each_breach(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))

    result = _from_plans(head, base=base_dir(tmp_path, catalog=FIFTY), catalog=FIFTY)

    assert result.returncode == 0, result.stderr
    money_lines = [line for line in result.stdout.splitlines() if "USD" in line]
    assert len(money_lines) == 5  # three scenarios, expected cost, worst case
    for line in money_lines:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        assert MONEY.fullmatch(cells[2]), line
        assert len(cells) == 5 and all(cell.endswith(" min") for cell in cells[3:]), line
    assert "whole likely weight moves to bad" in result.stdout
    assert result.stdout.endswith(FLAGS + HIGH_CONTROLS)


@pytest.mark.covers("14.5:verify")
def test_a_base_without_pricing_gives_the_section_without_the_cost_block(tmp_path):
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))

    old = _from_plans(head, base=base_dir(tmp_path, name="old", cost_model=_unpriced_cost_model(tmp_path)))
    priced = _from_plans(head)

    assert old.returncode == 0 and priced.returncode == 0, old.stderr + priced.stderr
    assert "USD" not in old.stdout and "Cost at Risk" not in old.stdout
    before, _, after = priced.stdout.partition("\nCost at Risk")
    assert after and old.stdout == before + "\n" + FLAGS + HIGH_CONTROLS


@pytest.mark.covers("14.5:verify")
def test_pricing_that_is_invalid_exits_1_naming_the_file_and_prints_nothing(tmp_path):
    base = base_dir(tmp_path)
    cost_model = base / "cost-model.yaml"
    text = cost_model.read_text(encoding="utf-8")
    cost_model.write_text(text.replace("beyond_min: 5,", "beyond_min: 0,"), encoding="utf-8")

    result = _from_plans(plans.write(tmp_path / "head.json", plans.committed()), base=base)

    assert result.returncode == 1 and result.stdout == ""
    assert f"{cost_model}: not valid cost model" in result.stderr and "Traceback" not in result.stderr


# Tier controls from the pull request's labels (story 14.6).


def _post_with_labels(tmp_path: Path, labels: list[str]) -> tuple[subprocess.CompletedProcess[str], Replay]:
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))
    routes = {
        ("GET", LABELS_LIST): labels,
        ("GET", f"{LABELS_LIST}&page=2"): ["labels-page-two"],
        ("GET", f"{COMMENTS}?per_page=100"): ["list-empty"],
        ("POST", COMMENTS): ["create"],
    }
    replay = Replay("", routes)
    server, api = replay.serve()
    try:
        return _post(head, DEFAULT_BASE, api), replay
    finally:
        server.shutdown()


def _tier_controls(comment: str) -> list[str]:
    return [line for line in comment.splitlines() if line.startswith("- `tier-control-")]


@pytest.mark.covers("14.6:AC-1", "14.6:AC-2", "14.6:verify")
def test_the_three_labels_clear_the_tier_control_findings_and_change_nothing_in_the_forecast(tmp_path):
    # labels-page-one and labels-page-two hold rollback-tested, bug, deploy-window and canary.
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    labelled, labelled_replay = _post_with_labels(tmp_path / "a", ["labels-page-one"])
    bare, _ = _post_with_labels(tmp_path / "b", ["list-empty"])

    assert labelled.returncode == 0, labelled.stderr
    assert bare.returncode == 0, bare.stderr
    assert [t for m, t, _ in labelled_replay.requests if m == "GET"][:2] == [LABELS_LIST, f"{LABELS_LIST}&page=2"]
    assert _tier_controls(labelled.stdout) == []
    assert [line.split("`")[1] for line in _tier_controls(bare.stdout)] == [
        "tier-control-canary",
        "tier-control-deploy-window",
        "tier-control-rollback-tested",
    ]
    assert all("(advisory)" in line and "Change Risk Tier high" in line for line in _tier_controls(bare.stdout))
    assert "Change Risk Tier: **High**" in labelled.stdout
    # The findings end the forecast section; the rest of the comment is the labelled one, byte for byte.
    assert bare.stdout == labelled.stdout + HIGH_CONTROLS
    assert (
        f"{MARKER}\nNo change to the resilience of any Business Service.\n\n## Change Cost Forecast\n\n" in bare.stdout
    )
    assert "The Change Risk Tier scores the planned resource changes themselves" in bare.stdout
    assert "## Policy Findings" not in bare.stdout


@pytest.mark.covers("14.6:verify")
def test_unrelated_labels_leave_every_expected_control_missing(tmp_path):
    result, _ = _post_with_labels(tmp_path, ["labels-unrelated"])

    assert result.returncode == 0, result.stderr
    assert len(_tier_controls(result.stdout)) == 3


@pytest.mark.covers("14.6:verify")
def test_a_local_run_without_post_to_reports_every_expected_control_missing(tmp_path):
    result = _from_plans(plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed())))

    assert result.returncode == 0, result.stderr
    assert len(_tier_controls(result.stdout)) == 3


@pytest.mark.covers("14.6:verify")
@pytest.mark.parametrize("answer", ["forbidden", None], ids=["403", "unrecorded-404"])
def test_a_failed_labels_call_exits_1_naming_the_pull_request_and_prints_and_posts_nothing(tmp_path, answer):
    routes = {("GET", LABELS_LIST): [answer]} if answer else {}
    replay = Replay("", routes)
    server, api = replay.serve()
    try:
        result = _post(
            plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed())), DEFAULT_BASE, api
        )
    finally:
        server.shutdown()

    assert result.returncode == 1 and result.stdout == ""
    assert "could not read the labels of octo/demo#7" in result.stderr and "Traceback" not in result.stderr
    assert [m for m, _, _ in replay.requests] == ["GET"]


@pytest.mark.covers("14.6:verify")
def test_an_unreadable_labels_page_exits_1_naming_the_pull_request(tmp_path):
    replay = Replay("", {("GET", LABELS_LIST): ["runs-empty"]})  # an object, not a list of labels
    server, api = replay.serve()
    try:
        result = _post(
            plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed())), DEFAULT_BASE, api
        )
    finally:
        server.shutdown()

    assert result.returncode == 1 and result.stdout == ""
    assert "octo/demo#7" in result.stderr


@pytest.mark.covers("14.6:verify")
@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["controls"].update(high=["rollback-tested", "on-call"]),
        lambda d: d["controls"].update(critical=["canary"]),
        lambda d: d["controls"].update(high="canary"),
    ],
    ids=["unknown-label", "unknown-tier", "not-a-list"],
)
def test_bad_controls_in_the_tier_data_exit_1_naming_the_file_and_print_nothing(tmp_path, edit):
    policies = policies_with_tier_data(tmp_path, edit)
    head = plans.write(tmp_path / "head.json", plans.with_postgres_replaced(plans.committed()))

    result = _from_plans(head, base=base_dir(tmp_path, policies=policies))

    assert result.returncode == 1 and result.stdout == ""
    assert "change-risk-tier.yaml" in result.stderr and "Traceback" not in result.stderr


@pytest.mark.covers("6.4:AC-2")
def test_the_example_branch_plan_reports_config_svc_under_both_business_services():
    """`config-svc-plan.json` is `tests/fixtures/estate/plan.json` as the example/config-svc branch
    regenerated it, so Terraform wrote the head side, not this test."""
    result = _from_plans(ROOT / "tests/fixtures/check/config-svc-plan.json")

    assert result.returncode == 0, result.stderr
    untested = result.stdout.split("\n## Untested Dependencies\n", 1)[1].split("\n## ", 1)[0]
    sections = dict(re.findall(r"### `([^`]+)`\n\n((?:- .*\n?)+)", untested))
    assert {service: names.strip() for service, names in sections.items()} == {
        "make-a-payment": "- `config-svc`",
        "view-balance": "- `config-svc`",
    }
    risks = result.stdout.split("\n## Concentration Risks\n", 1)[1].split("\n## ", 1)[0]
    assert risks.strip() == "- `config-svc`: `make-a-payment`, `view-balance`"
