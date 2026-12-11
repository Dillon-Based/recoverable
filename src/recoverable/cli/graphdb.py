"""The graph-database wiring: loads `graph.json` and the catalog into Neo4j and runs named queries."""

import json
from pathlib import Path

from recoverable.adapters.neo4j_graph import GraphDatabaseError, load as load_graph, run_query
from recoverable.cli.discover import _fail, valid_catalog
from recoverable.cli.runbooks import _load_graph
from recoverable.core.catalog import business_services


def load(graph: Path, catalog: Path, uri: str) -> None:
    """Clear the database and load the Components, edges and Business Services; exit 1 if unusable."""
    services = business_services(valid_catalog(catalog))
    parsed = _load_graph(graph)
    try:
        load_graph(uri, parsed, services)
    except GraphDatabaseError as exc:
        _fail("graphdb", exc)
    print(f"{uri}: loaded {len(parsed.components)} Components, {len(parsed.edges)} edges, {len(services)} Business Services")


def blast_radius(component: str, queries: Path, uri: str) -> None:
    """Print the Business Services that depend on `component` as JSON."""
    path = queries / "blast-radius.cypher"
    try:
        cypher = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _fail(path, exc)
    try:
        rows = run_query(uri, cypher, {"component": component})
    except GraphDatabaseError as exc:
        _fail("graphdb", exc)
    print(json.dumps({"component": component, "business_services": [row["id"] for row in rows]}, indent=2))
