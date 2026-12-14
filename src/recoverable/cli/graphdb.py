"""The graph-database wiring: loads `graph.json` and the catalog into Neo4j and runs named queries.

The Neo4j adapter is imported only when a subcommand runs, so registering the command costs every other command nothing.
"""

import argparse
import json
from pathlib import Path
from typing import Any

from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed
from recoverable.cli.inputs import load_inputs


def load(graph: Path, catalog: Path, uri: str) -> None:
    """Clear the database and load the Components, edges and Business Services; exit 1 if unusable."""
    from recoverable.adapters.neo4j_graph import GraphDatabaseError
    from recoverable.adapters.neo4j_graph import load as load_graph

    inputs = load_inputs(catalog=catalog, graph=graph)
    services, parsed = tuple(inputs.catalog.services.values()), inputs.graph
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
    from recoverable.adapters.neo4j_graph import GraphDatabaseError, run_query

    try:
        cypher = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CommandFailed(path, exc) from exc
    try:
        return run_query(uri, cypher, params)
    except GraphDatabaseError as exc:
        raise CommandFailed("graphdb", exc) from exc


_URI = "bolt://127.0.0.1:7687"
_URI_HELP = "Neo4j bolt URI (default: bolt://127.0.0.1:7687)"


def register(commands: flags.Commands) -> None:
    graphdb = commands.add_parser("graphdb", help="load graph.json and the catalog into Neo4j and query them")
    graphdb_commands = graphdb.add_subparsers(dest="graphdb_command", required=True)
    graphdb_load = graphdb_commands.add_parser("load", help="clear the database and load the graph and the catalog")
    flags.add_graph(graphdb_load)
    flags.add_catalog(graphdb_load)
    graphdb_load.add_argument("--uri", default=_URI, help=_URI_HELP)
    graphdb_load.set_defaults(run=_load)
    graphdb_query = graphdb_commands.add_parser("query", help="run a named query").add_subparsers(
        dest="query", required=True
    )
    graphdb_blast = graphdb_query.add_parser("blast-radius", help="the Business Services that depend on a Component")
    graphdb_blast.add_argument("--component", required=True, help="the Component id")
    graphdb_blast.set_defaults(run=_blast_radius)
    graphdb_critical = graphdb_query.add_parser(
        "critical-dependencies", help="every Component a Business Service depends on, and whether critically"
    )
    graphdb_critical.add_argument("--business-service", required=True, help="the Business Service id")
    graphdb_critical.set_defaults(run=_critical_dependencies)
    graphdb_risks = graphdb_query.add_parser(
        "concentration-risks", help="the Components two or more Business Services critically depend on"
    )
    graphdb_risks.set_defaults(run=_concentration_risks)
    for query_parser in (graphdb_blast, graphdb_critical, graphdb_risks):
        query_parser.add_argument(
            "--queries", type=Path, default=Path("graphdb/queries"), help="query directory (default: graphdb/queries)"
        )
        query_parser.add_argument("--uri", default=_URI, help=_URI_HELP)


def _load(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    load(args.graph, args.catalog, args.uri)


def _blast_radius(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    blast_radius(args.component, args.queries, args.uri)


def _critical_dependencies(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    critical_dependencies(args.business_service, args.queries, args.uri)


def _concentration_risks(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    concentration_risks(args.queries, args.uri)
