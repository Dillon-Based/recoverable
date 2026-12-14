"""The graph-database wiring: loads `graph.json` and the catalog into Neo4j and runs named queries."""

import json
from pathlib import Path
from typing import Any

from recoverable.adapters.neo4j_graph import GraphDatabaseError, run_query
from recoverable.adapters.neo4j_graph import load as load_graph
from recoverable.cli.discover import valid_catalog
from recoverable.cli.errors import CommandFailed
from recoverable.cli.runbooks import _load_graph
from recoverable.core.catalog import business_services


def load(graph: Path, catalog: Path, uri: str) -> None:
    """Clear the database and load the Components, edges and Business Services; exit 1 if unusable."""
    services = business_services(valid_catalog(catalog))
    parsed = _load_graph(graph)
    try:
        load_graph(uri, parsed, services)
    except GraphDatabaseError as exc:
        raise CommandFailed("graphdb", exc) from exc
    print(
        f"{uri}: loaded {len(parsed.components)} Components, {len(parsed.edges)} edges, {len(services)} Business Services"
    )


def blast_radius(component: str, queries: Path, uri: str) -> None:
    """Print the Business Services that depend on `component` as JSON."""
    rows = _query(queries / "blast-radius.cypher", uri, {"component": component})
    print(json.dumps({"component": component, "business_services": [row["id"] for row in rows]}, indent=2))


def critical_dependencies(business_service: str, queries: Path, uri: str) -> None:
    """Print every Component `business_service` depends on, and whether critically, as JSON."""
    rows = _query(queries / "critical-dependencies.cypher", uri, {"business_service": business_service})
    dependencies = [
        {"component": row["component"], "critical": row["critical"], "noncritical_reason": row["noncritical_reason"]}
        for row in rows
    ]
    print(json.dumps({"business_service": business_service, "dependencies": dependencies}, indent=2))


def concentration_risks(queries: Path, uri: str) -> None:
    """Print the Components two or more Business Services critically depend on as JSON."""
    rows = _query(queries / "concentration-risks.cypher", uri, {})
    print(json.dumps({"concentration_risks": [row["component"] for row in rows]}, indent=2))


def _query(path: Path, uri: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of the query in `path`; exit 1 if the file or the database is unusable."""
    try:
        cypher = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CommandFailed(path, exc) from exc
    try:
        return run_query(uri, cypher, params)
    except GraphDatabaseError as exc:
        raise CommandFailed("graphdb", exc) from exc
