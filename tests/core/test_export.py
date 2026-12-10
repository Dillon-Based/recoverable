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
