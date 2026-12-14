"""`core.policy_input`: one deterministic input document for the Policies."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.core.catalog import parse_catalog
from recoverable.core.model.graph import Graph
from recoverable.core.policy_input import build, to_bytes
from recoverable.core.status import dependency_statuses

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
GRAPH = Graph.model_validate_json((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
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
        "concentration_risks",
        "coverage",
        "planned_resources",
        "proposed",
    ]
    assert document["as_of"] == "2026-12-07T12:00:00Z"
    raw = to_bytes(document)
    assert raw.endswith(b"\n") and raw == f"{json.dumps(json.loads(raw), sort_keys=True, indent=2)}\n".encode()
    assert json.loads(raw)["base"]["edges"] and all("from" in e for e in json.loads(raw)["base"]["edges"])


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
        assert tuple(risks[side]) == concentration_risks(GRAPH)
        for component, services in risks[side].items():
            critical = {d.business_service for d in GRAPH.dependencies if d.critical and d.component == component}
            assert services == sorted(critical) and len(services) >= 2


@pytest.mark.covers("11.5:verify")
def test_planned_resources_are_passed_through_and_default_to_none():
    resource = {"address": "aws_s3_bucket.a", "type": "aws_s3_bucket", "tags_all": {}}
    assert build(GRAPH, GRAPH, CATALOG, AS_OF)["planned_resources"] == []
    assert build(GRAPH, GRAPH, CATALOG, AS_OF, planned_resources=[resource])["planned_resources"] == [resource]
