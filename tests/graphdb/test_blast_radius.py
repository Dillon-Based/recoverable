"""The Neo4j blast-radius query equals `core.graph.blast_radius` on the committed fixture (R8).

These tests need `make graphdb-up`; with the database absent they fail rather than skip.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.neo4j_graph import DEFAULT_URI, load, run_query
from recoverable.core.catalog import parse_catalog
from recoverable.core.graph import blast_radius
from recoverable.core.model.graph import Graph

pytestmark = [pytest.mark.graphdb, pytest.mark.p2]

REPO = Path(__file__).resolve().parents[2]
GRAPH = REPO / "tests/fixtures/discovery/graph.json"
CATALOG = REPO / "services.yaml"
FIXTURE_COMPONENTS = {"api", "card-network", "ledger-svc", "payments-svc", "postgres", "redis"}
QUERY = (REPO / "graphdb/queries/blast-radius.cypher").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def graph() -> Graph:
    return Graph.model_validate_json(GRAPH.read_text(encoding="utf-8"))


@pytest.fixture
def loaded(graph):
    load(DEFAULT_URI, graph, parse_catalog(load_catalog(CATALOG)).services.values())


def _counts() -> dict[str, int]:
    """Node counts per label and relationship counts per type."""
    nodes = run_query(DEFAULT_URI, "MATCH (n) RETURN labels(n)[0] AS k, count(n) AS n", {})
    rels = run_query(DEFAULT_URI, "MATCH ()-[r]->() RETURN type(r) AS k, count(r) AS n", {})
    return {row["k"]: row["n"] for row in nodes + rels}


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "recoverable.cli", *args], cwd=REPO, capture_output=True, text=True)


@pytest.mark.covers("10.1:AC-1")
def test_query_equals_core_for_every_component(graph, loaded):
    assert {c.id for c in graph.components} == FIXTURE_COMPONENTS
    for component in graph.components:
        rows = run_query(DEFAULT_URI, QUERY, {"component": component.id})
        assert tuple(row["id"] for row in rows) == blast_radius(graph, component.id), component.id


@pytest.mark.covers("10.1:AC-1")
def test_fixture_answers(graph, loaded):
    expected = {"postgres": ["make-a-payment", "view-balance"], "redis": ["make-a-payment"]}
    for component, services in expected.items():
        assert list(blast_radius(graph, component)) == services
        rows = run_query(DEFAULT_URI, QUERY, {"component": component})
        assert [row["id"] for row in rows] == services


@pytest.mark.covers("10.1:AC-1")
def test_second_load_leaves_one_copy_of_each(graph, loaded):
    first = _counts()
    assert first["Component"] == len(graph.components)
    load(DEFAULT_URI, graph, parse_catalog(load_catalog(CATALOG)).services.values())
    assert _counts() == first


def test_cli_prints_json(loaded):
    result = _cli("graphdb", "query", "blast-radius", "--component", "redis")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["business_services"] == ["make-a-payment"]


def test_cli_unknown_component_is_empty(loaded):
    result = _cli("graphdb", "query", "blast-radius", "--component", "nope")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["business_services"] == []


def test_cli_load_from_fixture(loaded):
    result = _cli("graphdb", "load", "--graph", str(GRAPH))
    assert result.returncode == 0, result.stderr


def test_absent_database_exits_one_without_traceback():
    result = _cli("graphdb", "query", "blast-radius", "--component", "redis", "--uri", "bolt://127.0.0.1:1")
    assert result.returncode == 1
    assert result.stderr.strip()
    assert "Traceback" not in result.stderr
