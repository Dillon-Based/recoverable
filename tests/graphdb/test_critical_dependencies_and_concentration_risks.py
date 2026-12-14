"""The Neo4j critical-dependencies and concentration-risks queries equal `core.graph` on every fixture (R2, R3).

Each graph is built by `core.graph.build`, loaded, and every query compared with the
`dependencies` and `concentration_risks` it computed. These tests need `make graphdb-up`;
with the database absent they fail rather than skip.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.neo4j_graph import DEFAULT_URI, load, run_query
from recoverable.core.catalog import parse_catalog
from recoverable.core.graph import blast_radius, build, concentration_risks
from recoverable.core.model.catalog import BusinessService
from recoverable.core.model.graph import Component, DeclaredEdge, Graph, Snapshot
from tests import builders

pytestmark = [pytest.mark.graphdb, pytest.mark.p2]

REPO = Path(__file__).resolve().parents[2]
GRAPH = REPO / "tests/fixtures/discovery/graph.json"
CATALOG = REPO / "services.yaml"
QUERIES = REPO / "graphdb/queries"
DEPENDENCIES = (QUERIES / "critical-dependencies.cypher").read_text(encoding="utf-8")
RISKS = (QUERIES / "concentration-risks.cypher").read_text(encoding="utf-8")
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)


def _component(component_id: str) -> Component:
    return Component(id=component_id, third_party=False, entry_point=False)


def _snapshot(components: list[Component], edges: list[tuple[str, str]]) -> Snapshot:
    return Snapshot(
        components=tuple(components),
        declared_edges=tuple(DeclaredEdge(source=a, target=b) for a, b in edges),
    )


def _service(
    service_id: str = "make-a-payment",
    *,
    does_not_call: tuple[str, ...] = (),
    noncritical: dict[str, str] | None = None,
) -> BusinessService:
    return builders.business_service(
        service_id, does_not_call=dict.fromkeys(does_not_call, "not called"), noncritical=noncritical
    )


def _catalog_services() -> tuple[BusinessService, ...]:
    return tuple(parse_catalog(load_catalog(CATALOG)).services.values())


def _estate(services: tuple[BusinessService, ...], *extra_edges: tuple[str, str]) -> Graph:
    """The committed estate's Components and edges, built again for `services`."""
    committed = Graph.model_validate_json(GRAPH.read_text(encoding="utf-8"))
    edges = [(e.source, e.target) for e in committed.edges] + list(extra_edges)
    known = {c.id for c in committed.components}
    added = [_component(c) for c in sorted({b for _, b in extra_edges} - known)]
    return build(_snapshot([*committed.components, *added], edges), "plan", AS_OF, services)


def _cycle() -> tuple[Graph, tuple[BusinessService, ...]]:
    services = (_service(),)
    graph = build(
        _snapshot([_component("api"), _component("redis")], [("api", "redis"), ("redis", "api")]),
        "plan",
        AS_OF,
        services,
    )
    return graph, services


def _fixtures() -> dict[str, tuple[Graph, tuple[BusinessService, ...]]]:
    catalog = _catalog_services()
    noncritical = (
        _service(noncritical={"ledger-svc": "Fallback available"}),
        _service("view-balance", does_not_call=("payments-svc",)),
    )
    return {
        "committed": (Graph.model_validate_json(GRAPH.read_text(encoding="utf-8")), catalog),
        "config-svc behind api": (_estate(catalog, ("api", "config-svc")), catalog),
        "non-critical": (_estate(noncritical), noncritical),
        "cycle": _cycle(),
    }


def _loaded(name: str) -> Graph:
    graph, services = _fixtures()[name]
    load(DEFAULT_URI, graph, services)
    return graph


def _dependency_rows(business_service: str) -> list[dict]:
    return run_query(DEFAULT_URI, DEPENDENCIES, {"business_service": business_service})


def _risks() -> list[str]:
    return [row["component"] for row in run_query(DEFAULT_URI, RISKS, {})]


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "recoverable.cli", *args], cwd=REPO, capture_output=True, text=True)


@pytest.mark.parametrize("name", ["committed", "config-svc behind api", "non-critical", "cycle"])
@pytest.mark.covers("10.2:AC-1")
def test_queries_equal_core_graph(name):
    graph, services = _fixtures()[name]
    load(DEFAULT_URI, graph, services)
    for service in services:
        expected = [
            {"component": d.component, "critical": d.critical, "noncritical_reason": d.noncritical_reason}
            for d in graph.dependencies
            if d.business_service == service.id
        ]
        assert _dependency_rows(service.id) == expected, service.id
    assert tuple(_risks()) == concentration_risks(graph)


@pytest.mark.covers("10.2:AC-1")
def test_committed_answers():
    _loaded("committed")
    assert _risks() == ["api", "ledger-svc", "postgres"]
    rows = run_query(DEFAULT_URI, RISKS, {})
    assert all(row["business_services"] == 2 for row in rows)
    assert _dependency_rows("view-balance") == [
        {"component": component, "critical": True, "noncritical_reason": None}
        for component in ("api", "ledger-svc", "postgres")
    ]


@pytest.mark.covers("10.2:AC-1")
def test_config_svc_behind_api_is_a_risk_of_both():
    _loaded("config-svc behind api")
    for service in ("make-a-payment", "view-balance"):
        rows = {row["component"]: row for row in _dependency_rows(service)}
        assert rows["config-svc"]["critical"] is True, service
    assert "config-svc" in _risks()


@pytest.mark.covers("10.2:AC-1")
def test_noncritical_stays_in_blast_radius_but_not_the_risks():
    graph = _loaded("non-critical")
    rows = {row["component"]: row for row in _dependency_rows("make-a-payment")}
    assert rows["ledger-svc"] == {
        "component": "ledger-svc",
        "critical": False,
        "noncritical_reason": "Fallback available",
    }
    blast = run_query(
        DEFAULT_URI, (QUERIES / "blast-radius.cypher").read_text(encoding="utf-8"), {"component": "ledger-svc"}
    )
    assert [row["id"] for row in blast] == ["make-a-payment", "view-balance"] == list(blast_radius(graph, "ledger-svc"))
    assert _risks() == ["api", "postgres"]


def test_does_not_call_is_never_entered():
    _loaded("non-critical")
    components = {row["component"] for row in _dependency_rows("view-balance")}
    assert components.isdisjoint({"payments-svc", "redis", "card-network"})
    assert {"api", "ledger-svc", "postgres"} <= components


@pytest.mark.covers("10.2:AC-1")
def test_cycle_lists_each_component_once():
    _loaded("cycle")
    assert [row["component"] for row in _dependency_rows("make-a-payment")] == ["api", "redis"]
    assert _risks() == []


def test_cli_critical_dependencies_prints_json():
    _loaded("committed")
    result = _cli("graphdb", "query", "critical-dependencies", "--business-service", "view-balance")
    assert result.returncode == 0, result.stderr
    document = json.loads(result.stdout)
    assert document["business_service"] == "view-balance"
    assert [d["component"] for d in document["dependencies"]] == ["api", "ledger-svc", "postgres"]
    assert all(d["critical"] is True and d["noncritical_reason"] is None for d in document["dependencies"])


def test_cli_concentration_risks_prints_json():
    _loaded("committed")
    result = _cli("graphdb", "query", "concentration-risks")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"concentration_risks": ["api", "ledger-svc", "postgres"]}


def test_cli_unknown_business_service_is_empty():
    _loaded("committed")
    result = _cli("graphdb", "query", "critical-dependencies", "--business-service", "nope")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"business_service": "nope", "dependencies": []}


@pytest.mark.parametrize(
    "query", [["critical-dependencies", "--business-service", "view-balance"], ["concentration-risks"]]
)
def test_absent_database_exits_one_without_traceback(query):
    result = _cli("graphdb", "query", *query, "--uri", "bolt://127.0.0.1:1")
    assert result.returncode == 1
    assert result.stderr.strip()
    assert "Traceback" not in result.stderr
