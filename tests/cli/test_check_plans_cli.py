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
    head: Path, base: Path = plans.COMMITTED_PLAN, observed: Path = OBSERVED, policies: Path | None = None, **kwargs
) -> subprocess.CompletedProcess[str]:
    extra = ("--policies", str(policies)) if policies else ()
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
    assert from_plans.stdout == from_graphs.stdout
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


@pytest.mark.parametrize(
    "args",
    [
        ["--base-plan", "a.json"],
        ["--base-plan", "a.json", "--head-plan", "b.json"],
        ["--base-graph", "a.json", "--head-graph", "b.json", "--observed", "o.json"],
        [
            "--base-graph",
            "a.json",
            "--head-graph",
            "b.json",
            "--base-plan",
            "a.json",
            "--head-plan",
            "b.json",
            "--observed",
            "o.json",
        ],
        [],
    ],
)
def test_a_wrong_mix_of_inputs_is_a_usage_error(args):
    result = _check(*args)

    assert result.returncode == 2 and result.stdout == ""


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


@pytest.mark.covers("11.5:verify")
def test_untagged_planned_resource_is_a_named_advisory_finding_and_exit_0(tmp_path):
    result = _from_plans(_plan_with(tmp_path, "head.json", tags_all={"team": "x"}))

    assert result.returncode == 0, result.stderr
    assert (
        "- `demo-tag-missing` (advisory): planned resource aws_s3_bucket.stray has no recoverable:demo tag"
        in result.stdout
    )


@pytest.mark.covers("11.5:verify")
def test_tagged_or_untaggable_resources_and_the_committed_plan_give_no_demo_tag_finding(tmp_path):
    assert "demo-tag-missing" not in _from_plans(plans.COMMITTED_PLAN).stdout
    assert (
        "demo-tag-missing"
        not in _from_plans(_plan_with(tmp_path, "tagged.json", tags_all={"recoverable:demo": "true"})).stdout
    )
    assert "demo-tag-missing" not in _from_plans(_plan_with(tmp_path, "untaggable.json", tags_all=None)).stdout


def promoted_policies(tmp_path: Path) -> Path:
    """A copy of `policies/` with (d)'s one severity line changed to gating."""
    copy = tmp_path / "policies"
    shutil.copytree(ROOT / "policies", copy)
    path = copy / "demo_tag.rego"
    text = path.read_text(encoding="utf-8")
    assert text.count('severity := "advisory"') == 1
    path.write_text(text.replace('severity := "advisory"', 'severity := "gating"'), encoding="utf-8")
    return copy


@pytest.mark.covers("11.6:verify")
def test_every_shipped_policy_declares_advisory():
    policies = sorted(
        rego
        for rego in (ROOT / "policies").glob("*.rego")
        if not rego.name.endswith("_test.rego") and rego.name != "lib.rego"
    )
    # A new Policy joins this list, so the check below can never pass by finding nothing.
    assert [rego.stem for rego in policies] == ["catalog", "concentration", "coverage", "demo_tag", "third_party_added"]
    for rego in policies:
        text = rego.read_text(encoding="utf-8")
        assert 'severity := "advisory"' in text and "gating" not in text, rego.name


@pytest.mark.covers("11.6:verify")
def test_promoting_policy_d_changes_one_line_and_fails_the_check_on_the_untagged_fixture(tmp_path):
    head = _plan_with(tmp_path, "head.json", tags_all={"team": "x"})
    copy = promoted_policies(tmp_path)
    before = (ROOT / "policies/demo_tag.rego").read_text(encoding="utf-8").splitlines()
    after = (copy / "demo_tag.rego").read_text(encoding="utf-8").splitlines()
    assert len(before) == len(after)
    assert [(a, b) for a, b in zip(before, after, strict=True) if a != b] == [
        ('severity := "advisory"', 'severity := "gating"')
    ]

    shipped = _from_plans(head)
    promoted = _from_plans(head, policies=copy)

    assert (
        shipped.returncode == 0 and "demo-tag-missing` (advisory)" in shipped.stdout and "GATING" not in shipped.stdout
    )
    assert promoted.returncode == 1, promoted.stderr
    assert (
        "- **GATING** `demo-tag-missing` (gating): planned resource aws_s3_bucket.stray has no recoverable:demo tag"
        in promoted.stdout
    )
    assert "The check failed because of the gating Policy Findings" in promoted.stdout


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
