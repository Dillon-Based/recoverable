"""Static checks: every Component has an experiments.yaml entry and every `adapter: fis`
entry has a tagged FIS template, with the timings the redis Experiment needs."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.core.catalog import parse_catalog
from recoverable.core.disruption import ABORT_CEILING_S, abort_deadline_s
from recoverable.core.experiment import ExperimentSpec, parse_experiments
from recoverable.core.graph import blast_radius
from recoverable.core.model.graph import Graph

pytestmark = pytest.mark.p1

TEMPLATE = "aws_fis_experiment_template"
# The FIS templates the estate plan creates: one per `adapter: fis` entry.
PLANNED_TEMPLATES = {
    f"{TEMPLATE}.{name}"
    for name in (
        "postgres",
        "redis",
        "redis_forced_abort",
        "stop_api",
        "stop_ledger",
        "stop_payments",
    )
}


@pytest.fixture
def specs(repo_root: Path) -> dict[str, ExperimentSpec]:
    return parse_experiments(load_catalog(repo_root / "experiments.yaml"))


@pytest.fixture
def graph(repo_root: Path) -> Graph:
    return Graph.model_validate_json((repo_root / "tests/fixtures/discovery/graph.json").read_bytes())


@pytest.fixture
def planned_templates(repo_root: Path) -> dict[str, dict]:
    plan = json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())
    return {
        r["address"]: r["change"]["after"]
        for r in plan["resource_changes"]
        if r["type"] == TEMPLATE and r["mode"] == "managed"
    }


def test_every_component_with_a_critical_dependency_has_an_entry(specs, graph) -> None:
    targeted = {spec.target_component for spec in specs.values()}
    critical = {d.component for d in graph.dependencies if d.critical}
    assert [c for c in sorted(critical) if c not in targeted] == []


@pytest.mark.covers("5.3:AC-2")
def test_every_fis_entry_has_a_planned_demo_tagged_template(specs, planned_templates) -> None:
    by_experiment = {(t.get("tags") or {}).get("recoverable:experiment"): t for t in planned_templates.values()}
    fis = [name for name, spec in specs.items() if spec.adapter == "fis"]
    assert fis
    for name in fis:
        assert name in by_experiment, f"{name}: no planned FIS template tagged for it"
        assert by_experiment[name]["tags"]["recoverable:demo"] == "true", name
        assert f"fis:experiment-template/{name}" in specs[name].resources, name


@pytest.mark.covers("5.3:AC-2")
def test_no_template_carries_a_component_tag(planned_templates) -> None:
    assert set(planned_templates) == PLANNED_TEMPLATES
    for address, template in planned_templates.items():
        assert "recoverable:component" not in (template.get("tags") or {}), address


def test_fault_durations(specs) -> None:
    expected = {"api": 60, "payments-svc": 60, "ledger-svc": 60, "postgres": 90, "redis": 60, "redis-forced-abort": 480}
    assert {n: specs[n].fault_duration_s for n in expected} == expected


@pytest.mark.covers("5.5:verify")
def test_redis_timing_against_the_strictest_impact_tolerance(repo_root, specs, graph) -> None:
    tolerances = {
        s.id: s.impact_tolerance.seconds
        for s in parse_catalog(load_catalog(repo_root / "services.yaml")).services.values()
    }
    t = min(tolerances[s] for s in blast_radius(graph, "redis"))
    assert t < specs["redis"].fault_duration_s < 2 * t
    variant = specs["redis-forced-abort"]
    assert variant.target_component == "redis"
    assert (
        abort_deadline_s([tolerances[s] for s in blast_radius(graph, "redis")])
        < variant.fault_duration_s
        <= ABORT_CEILING_S
    )


def _template_blocks(repo_root: Path) -> dict[str, str]:
    from tests.test_estate_terraform import _blocks

    text = (repo_root / "infra/estate/fis_experiments.tf").read_text()
    return {k: v for k, v in _blocks(text).items() if k.startswith(TEMPLATE + ".")}


def test_template_mechanisms_and_durations(repo_root) -> None:
    blocks = _template_blocks(repo_root)
    pair = r'\s*\{\s*key\s*=\s*"([^"]+)"\s*value\s*=\s*"([^"]+)"'

    def action(name):
        return re.findall(r'action_id\s*=\s*"([^"]+)"', blocks[f"{TEMPLATE}.{name}"])

    for name in ("stop_api", "stop_payments", "stop_ledger"):
        block = blocks[f"{TEMPLATE}.{name}"]
        assert action(name) == ["aws:ecs:stop-task"]
        assert 'selection_mode = "COUNT(1)"' in block
        assert '"RUNNING"' in block
    assert action("postgres") == ["aws:rds:reboot-db-instances"]
    assert dict(re.findall("parameter" + pair, blocks[f"{TEMPLATE}.postgres"]))["forceFailover"] == "true"
    for name, duration in (("redis", "PT1M"), ("redis_forced_abort", "PT8M")):
        params = dict(re.findall("parameter" + pair, blocks[f"{TEMPLATE}.{name}"]))
        assert action(name) == ["aws:ecs:task-network-blackhole-port"]
        assert params == {
            "duration": duration,
            "port": "6379",
            "trafficType": "egress",
            "useEcsFaultInjectionEndpoints": "true",
        }


def test_template_targets_select_demo_tagged_tasks_of_the_right_component(repo_root) -> None:
    blocks = _template_blocks(repo_root)
    pair = r'resource_tag\s*\{\s*key\s*=\s*"([^"]+)"\s*value\s*=\s*"([^"]+)"'
    for name, component in (
        ("stop_api", "api"),
        ("stop_payments", "payments-svc"),
        ("stop_ledger", "ledger-svc"),
        ("redis", "payments-svc"),
        ("redis_forced_abort", "payments-svc"),
    ):
        tags = dict(re.findall(pair, blocks[f"{TEMPLATE}.{name}"]))
        assert tags == {"recoverable:demo": "true", "recoverable:component": component}, name
    assert "aws_db_instance.postgres.arn" in blocks[f"{TEMPLATE}.postgres"]


def test_experiment_role_policy_is_scoped_to_the_demo_estate(repo_root) -> None:
    from tests.test_estate_terraform import _blocks

    policy = _blocks((repo_root / "infra/estate/fis_experiments.tf").read_text())["aws_iam_role_policy.fis_experiments"]
    assert "local.demo_task_arns" in policy
    assert "aws_db_instance.postgres.arn" in policy
    assert re.findall(r'Resource\s*=\s*"\*"', policy) == ['Resource = "*"']  # tag:GetResources only
