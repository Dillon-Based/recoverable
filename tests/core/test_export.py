"""`core.export` and `core.report`: the site-data export and the page rendered from it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.ledger_store import load_records
from recoverable.core.export import MissingDependencies, build, site_data_schema, to_bytes
from recoverable.core.model.graph import Graph

pytestmark = pytest.mark.p1

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
GRAPH = Graph.model_validate_json((ROOT / "tests/fixtures/discovery/graph.json").read_bytes())
CATALOG = load_catalog(ROOT / "tests/fixtures/services-180.yaml")
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"


def test_one_failed_ledger_gives_8_of_9():
    data = build(GRAPH, CATALOG, load_records(LEDGER), AS_OF)
    assert data.coverage.text == "8/9"
    assert {s.id: s.coverage.text for s in data.business_services} == {"make-a-payment": "5/6", "view-balance": "3/3"}
    failing = [(s.id, d.component) for s in data.business_services for d in s.dependencies if d.status == "Failing"]
    assert failing == [("make-a-payment", "card-network")]
    assert [s.id for s in data.business_services] == sorted(s.id for s in data.business_services)


def test_empty_ledger_is_all_untested():
    data = build(GRAPH, CATALOG, [], AS_OF)
    assert data.coverage.text == "0/9"
    assert all(d.status == "Untested" and d.evidence is None for s in data.business_services for d in s.dependencies)


def test_catalog_service_without_dependencies_is_refused():
    catalog = {"services": {**CATALOG["services"], "ghost-service": {"name": "Ghost"}}}
    with pytest.raises(MissingDependencies, match="ghost-service"):
        build(GRAPH, catalog, [], AS_OF)


def test_export_is_deterministic_and_matches_schema():
    first = to_bytes(build(GRAPH, CATALOG, load_records(LEDGER), AS_OF))
    assert first == to_bytes(build(GRAPH, CATALOG, load_records(LEDGER), AS_OF))
    jsonschema.validate(json.loads(first), site_data_schema())
    assert first.endswith(b"\n") and json.loads(first)["coverage"] == {"passing": 8, "text": "8/9", "total": 9}


def test_schema_file_is_committed_and_current():
    from recoverable.core.schemas import schema_files

    committed = (ROOT / "schemas/site-data.schema.json").read_bytes()
    assert committed == schema_files()["site-data.schema.json"]


def _export_json():
    return json.loads(to_bytes(build(GRAPH, CATALOG, load_records(LEDGER), AS_OF)))


def test_components_and_edges_equal_the_graph():
    doc = _export_json()
    assert [(c["id"], c["third_party"], c["entry_point"]) for c in doc["components"]] == [
        (c.id, c.third_party, c.entry_point) for c in sorted(GRAPH.components, key=lambda c: c.id)
    ]
    assert doc["edges"] == [e.model_dump(by_alias=True) for e in GRAPH.edges]


def test_blast_radius_per_component():
    radius = {c["id"]: c["blast_radius"] for c in _export_json()["components"]}
    assert radius["postgres"] == ["make-a-payment", "view-balance"]
    assert radius["redis"] == ["make-a-payment"]
    assert {c["id"] for c in _export_json()["components"] if c["third_party"]} == {"card-network"}


def test_blast_radius_matches_an_independent_walk_of_the_edges():
    """P2-013: recompute each Blast Radius from the edges and entry points alone."""
    doc = _export_json()
    callees: dict[str, list[str]] = {}
    for edge in doc["edges"]:
        callees.setdefault(edge["from"], []).append(edge["to"])
    services = CATALOG["services"]
    for component in doc["components"]:
        expected = []
        for service_id, service in services.items():
            blocked = set(service.get("does_not_call", {}))
            seen, pending = {service["entry_point"]}, [service["entry_point"]]
            while pending:
                for nxt in callees.get(pending.pop(), ()):
                    if nxt not in seen and nxt not in blocked:
                        seen.add(nxt)
                        pending.append(nxt)
            if component["id"] in seen:
                expected.append(service_id)
        assert component["blast_radius"] == sorted(expected), component["id"]


def test_hidden_coupling_is_marked():
    hidden = [(e["from"], e["to"]) for e in _export_json()["edges"] if e["hidden_coupling"]]
    assert hidden == [("payments-svc", "postgres")]
