"""`core.policy_input`: one deterministic input document for the Policies."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.core.catalog import parse_catalog
from recoverable.core.policy_input import build, planned_changes, to_bytes
from recoverable.core.status import dependency_statuses
from tests.builders import graph
from tests.support import plans

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
GRAPH = graph()
CATALOG = parse_catalog(yaml.safe_load((ROOT / "tests/fixtures/services-180.yaml").read_text(encoding="utf-8")))

pytestmark = pytest.mark.p1


@pytest.mark.covers("11.1:verify")
def test_same_inputs_give_identical_bytes():
    assert to_bytes(build(GRAPH, GRAPH, CATALOG, AS_OF)) == to_bytes(build(GRAPH, GRAPH, CATALOG, AS_OF))


@pytest.mark.covers("11.1:verify")
def test_keys_and_canonical_form():
    document = build(GRAPH, GRAPH, CATALOG, AS_OF)
    assert sorted(document) == [
        "as_of",
        "base",
        "catalog",
        "change_risk_tier",
        "changed_components",
        "concentration_risks",
        "coverage",
        "dependency_statuses",
        "labels",
        "planned_changes",
        "planned_resources",
        "proposed",
    ]
    assert document["planned_changes"] == document["changed_components"] == document["dependency_statuses"] == []
    assert document["change_risk_tier"] is None
    assert document["labels"] == []
    assert document["as_of"] == "2026-12-07T12:00:00Z"
    raw = to_bytes(document)
    assert raw.endswith(b"\n") and raw == f"{json.dumps(json.loads(raw), sort_keys=True, indent=2)}\n".encode()
    assert json.loads(raw)["base"]["edges"] and all("from" in e for e in json.loads(raw)["base"]["edges"])


@pytest.mark.covers("14.6:verify")
def test_labels_are_sorted_without_repeats():
    document = build(GRAPH, GRAPH, CATALOG, AS_OF, labels=["deploy-window", "bug", "canary", "bug"])
    assert document["labels"] == ["bug", "canary", "deploy-window"]


@pytest.mark.covers("11.2:verify")
def test_coverage_equals_core_status_for_the_same_graph_and_records():
    records = load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed")
    report = dependency_statuses(GRAPH, records, as_of=AS_OF)
    coverage = build(GRAPH, GRAPH, CATALOG, AS_OF, records)["coverage"]["proposed"]
    services = {d.business_service for d in report.dependencies}
    assert set(coverage) == services
    for service in services:
        expected = report.coverage(service)
        assert coverage[service] == {"passing": expected.passing, "total": expected.total}
    assert any(c["passing"] < c["total"] for c in coverage.values())


@pytest.mark.covers("11.3:verify")
def test_concentration_risks_equal_core_graph_for_the_same_graphs():
    from recoverable.core.graph import concentration_risks

    risks = build(GRAPH, GRAPH, CATALOG, AS_OF)["concentration_risks"]
    for side in ("base", "proposed"):
        assert tuple(risks[side]) == concentration_risks(GRAPH) == ("api", "ledger-svc", "postgres")
        for component, services in risks[side].items():
            critical = {d.business_service for d in GRAPH.dependencies if d.critical and d.component == component}
            assert services == sorted(critical) and len(services) >= 2


@pytest.mark.covers("11.5:verify")
def test_planned_resources_are_passed_through_and_default_to_none():
    resource = {"address": "aws_s3_bucket.a", "type": "aws_s3_bucket", "tags_all": {}}
    assert build(GRAPH, GRAPH, CATALOG, AS_OF)["planned_resources"] == []
    assert build(GRAPH, GRAPH, CATALOG, AS_OF, planned_resources=[resource])["planned_resources"] == [resource]


TIER_DATA = plans.tier_data()
PG = plans.planned_value("aws_db_instance.postgres", "postgres", db_name="ledger", instance_class="db.t4g.micro")


@pytest.mark.parametrize(
    ("head", "action"),
    [
        (
            plans.planned_value("aws_db_instance.postgres", "postgres", db_name="other", instance_class="db.t4g.micro"),
            "replace",
        ),
        (
            plans.planned_value(
                "aws_db_instance.postgres", "postgres", db_name="ledger", instance_class="db.t4g.small"
            ),
            "update",
        ),
        # A force-replace attribute that appears is a change too.
        (
            plans.planned_value(
                "aws_db_instance.postgres",
                "postgres",
                db_name="ledger",
                instance_class="db.t4g.micro",
                storage_encrypted=True,
            ),
            "replace",
        ),
    ],
    ids=["force-replace-attribute", "other-attribute", "added-force-replace-attribute"],
)
def test_a_changed_resource_is_a_replace_only_when_a_force_replace_attribute_changes(head, action):
    address = "aws_db_instance.postgres"
    assert planned_changes({address: PG}, {address: head}, TIER_DATA) == [
        {"address": address, "type": "aws_db_instance", "component": "postgres", "action": action}
    ]


def test_without_tier_data_no_change_is_a_replace():
    head = plans.planned_value("aws_db_instance.postgres", "postgres", db_name="other", instance_class="db.t4g.micro")
    [change] = planned_changes({"aws_db_instance.postgres": PG}, {"aws_db_instance.postgres": head}, None)
    assert change["action"] == "update"


def test_creates_deletes_and_unchanged_resources_sorted_by_address():
    base = {
        "aws_db_instance.postgres": PG,
        "aws_s3_bucket.gone": plans.planned_value("aws_s3_bucket.gone", "ledger-svc", bucket="b"),
        "aws_ecs_cluster.demo": plans.planned_value("aws_ecs_cluster.demo", None, name="demo"),
    }
    head = {
        "aws_db_instance.postgres": PG,
        "aws_ecs_cluster.demo": plans.planned_value("aws_ecs_cluster.demo", None, name="demo"),
        "aws_ecs_service.config_svc": plans.planned_value("aws_ecs_service.config_svc", "config-svc", name="c"),
        "aws_iam_role.x": plans.planned_value("aws_iam_role.x", None, name="x"),
    }
    assert planned_changes(base, head, TIER_DATA) == [
        {
            "address": "aws_ecs_service.config_svc",
            "type": "aws_ecs_service",
            "component": "config-svc",
            "action": "create",
        },
        {"address": "aws_iam_role.x", "type": "aws_iam_role", "component": None, "action": "create"},
        {"address": "aws_s3_bucket.gone", "type": "aws_s3_bucket", "component": "ledger-svc", "action": "delete"},
    ]


def test_a_delete_takes_the_base_component_and_a_change_the_head_one():
    base = {"aws_s3_bucket.a": plans.planned_value("aws_s3_bucket.a", "ledger-svc", bucket="a")}
    head = {"aws_s3_bucket.a": plans.planned_value("aws_s3_bucket.a", "payments-svc", bucket="a", tags={"x": "y"})}
    assert planned_changes(base, head, None)[0]["component"] == "payments-svc"
    assert planned_changes(base, {}, None)[0]["component"] == "ledger-svc"


def test_identical_or_empty_planned_values_have_no_changes():
    assert planned_changes({"aws_db_instance.postgres": PG}, {"aws_db_instance.postgres": PG}, TIER_DATA) == []
    assert planned_changes({}, {}, TIER_DATA) == []


def test_changed_components_carry_their_critical_blast_radius_and_dependency_statuses():
    records = load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed")
    head = {"aws_db_instance.postgres": plans.planned_value("aws_db_instance.postgres", "postgres", db_name="other")}
    base = {"aws_db_instance.postgres": plans.planned_value("aws_db_instance.postgres", "postgres", db_name="ledger")}
    document = build(GRAPH, GRAPH, CATALOG, AS_OF, records, base_planned=base, head_planned=head, tier_data=TIER_DATA)

    expected = tuple(
        sorted({d.business_service for d in GRAPH.dependencies if d.critical and d.component == "postgres"})
    )
    assert expected
    assert document["changed_components"] == [{"component": "postgres", "blast_radius": list(expected)}]
    report = {
        (d.business_service, d.component): str(d.status)
        for d in dependency_statuses(GRAPH, records, as_of=AS_OF).dependencies
    }
    assert document["dependency_statuses"] == [
        {"business_service": s, "component": "postgres", "status": report[(s, "postgres")]} for s in expected
    ]
    assert document["change_risk_tier"] == TIER_DATA


def test_a_component_gone_from_the_proposed_graph_takes_its_blast_radius_from_the_base_graph():
    proposed = GRAPH.model_copy(
        update={
            "components": tuple(c for c in GRAPH.components if c.id != "postgres"),
            "dependencies": tuple(d for d in GRAPH.dependencies if d.component != "postgres"),
        }
    )
    base_planned = {
        "aws_db_instance.postgres": plans.planned_value("aws_db_instance.postgres", "postgres", db_name="ledger")
    }
    document = build(GRAPH, proposed, CATALOG, AS_OF, base_planned=base_planned, head_planned={}, tier_data=TIER_DATA)

    expected = sorted({d.business_service for d in GRAPH.dependencies if d.critical and d.component == "postgres"})
    assert expected
    assert document["changed_components"] == [{"component": "postgres", "blast_radius": expected}]
    assert document["dependency_statuses"] == [
        {"business_service": s, "component": "postgres", "status": "Untested"} for s in expected
    ]


def test_untagged_changes_have_no_changed_component():
    head = {"aws_iam_role.x": plans.planned_value("aws_iam_role.x", None, name="x")}
    document = build(GRAPH, GRAPH, CATALOG, AS_OF, base_planned={}, head_planned=head, tier_data=TIER_DATA)
    assert (
        document["planned_changes"] and document["changed_components"] == [] and document["dependency_statuses"] == []
    )
