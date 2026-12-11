"""`recoverable check` from base and head plans: the same comment as from their graphs."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.support import plans

ROOT = Path(__file__).resolve().parents[2]
ESTATE = ROOT / "tests/fixtures/estate"
OBSERVED = ESTATE / "observed.json"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
AS_OF = "2026-12-07T12:00:00Z"
MARKER = "<!-- recoverable:resilience-check -->"

pytestmark = pytest.mark.p1


def _main(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", *args],
        cwd=cwd, capture_output=True, text=True,
    )


def _check(*args: str, cwd: Path = ROOT, catalog: Path = CATALOG) -> subprocess.CompletedProcess[str]:
    return _main(cwd, "check", "--ledger", str(LEDGER), "--catalog", str(catalog), "--as-of", AS_OF, *args)


def _head_plan(tmp_path: Path) -> Path:
    path = tmp_path / "head-plan.json"
    path.write_text(json.dumps(plans.with_config_svc(json.loads(plans.COMMITTED_PLAN.read_text(encoding="utf-8")))), encoding="utf-8")
    return path


def _graph(tmp_path: Path, plan: Path, name: str) -> Path:
    """The graph `discover` writes for `plan`, for the comparison."""
    work = tmp_path / name
    work.mkdir()
    done = _main(work, "discover", "--plan", str(plan), "--observed", str(OBSERVED), "--catalog", str(CATALOG), "--as-of", AS_OF)
    assert done.returncode == 0, done.stderr
    return work / "state/graph.json"


def _from_plans(head: Path, base: Path = plans.COMMITTED_PLAN, observed: Path = OBSERVED, **kwargs) -> subprocess.CompletedProcess[str]:
    return _check("--base-plan", str(base), "--head-plan", str(head), "--observed", str(observed), **kwargs)


@pytest.mark.covers("6.2:verify", "6.4:AC-2")
def test_plans_give_the_comment_that_their_graphs_give(tmp_path):
    head = _head_plan(tmp_path)
    from_plans = _from_plans(head)
    from_graphs = _check("--base-graph", str(_graph(tmp_path, plans.COMMITTED_PLAN, "b")), "--head-graph", str(_graph(tmp_path, head, "h")))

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
        "missing-observed": ({"head": _head_plan(tmp_path), "observed": tmp_path / "nope.json"}, tmp_path / "nope.json"),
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
        ["--base-graph", "a.json", "--head-graph", "b.json", "--base-plan", "a.json", "--head-plan", "b.json", "--observed", "o.json"],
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
    document = json.loads(plans.COMMITTED_PLAN.read_text(encoding="utf-8"))
    values = {} if tags_all is None else {"tags_all": tags_all}
    document["planned_values"]["root_module"]["resources"].append(
        {"address": "aws_s3_bucket.stray", "mode": "managed", "type": "aws_s3_bucket", "name": "stray", "values": values}
    )
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_untagged_planned_resource_is_a_named_advisory_finding_and_exit_0(tmp_path):
    result = _from_plans(_plan_with(tmp_path, "head.json", tags_all={"team": "x"}))

    assert result.returncode == 0, result.stderr
    assert "- `demo-tag-missing` (advisory): planned resource aws_s3_bucket.stray has no recoverable:demo tag" in result.stdout


def test_tagged_or_untaggable_resources_and_the_committed_plan_give_no_demo_tag_finding(tmp_path):
    assert "demo-tag-missing" not in _from_plans(plans.COMMITTED_PLAN).stdout
    assert "demo-tag-missing" not in _from_plans(_plan_with(tmp_path, "tagged.json", tags_all={"recoverable:demo": "true"})).stdout
    assert "demo-tag-missing" not in _from_plans(_plan_with(tmp_path, "untaggable.json", tags_all=None)).stdout
