"""Load `graph.json` and the catalog into Neo4j, and run a query (AD-3). The only module that imports `neo4j`."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from neo4j import GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError

from recoverable.core.model.catalog import BusinessService
from recoverable.core.model.graph import Graph

DEFAULT_URI = "bolt://127.0.0.1:7687"


class GraphDatabaseError(Exception):
    """The database is unreachable or rejected a statement."""


def load(uri: str, graph: Graph, services: Iterable[BusinessService]) -> None:
    """Replace the database's contents with the Components, `CALLS` edges and Business Services.

    Only `edges[]` and the catalog are loaded, never `dependencies[]` (AD-2). One transaction.
    """
    components = [c.model_dump() for c in graph.components]
    calls = [
        {"from": e.source, "to": e.target, "hidden_coupling": e.hidden_coupling, "kind": e.kind} for e in graph.edges
    ]
    business_services = [
        {
            "id": s.id,
            "entry_point": s.entry_point,
            "does_not_call": sorted(s.does_not_call),
            "noncritical": [{"component": c, "reason": r} for c, r in sorted(s.noncritical_reasons.items())],
        }
        for s in services
    ]

    def work(tx: Any) -> None:
        tx.run("MATCH (n) DETACH DELETE n")
        tx.run(
            "UNWIND $components AS c "
            "CREATE (:Component {id: c.id, entry_point: c.entry_point, third_party: c.third_party})",
            components=components,
        )
        tx.run(
            "UNWIND $calls AS e "
            "MATCH (a:Component {id: e.from}), (b:Component {id: e.to}) "
            "CREATE (a)-[:CALLS {hidden_coupling: e.hidden_coupling, kind: e.kind}]->(b)",
            calls=calls,
        )
        tx.run(
            "UNWIND $services AS s "
            "CREATE (bs:BusinessService {id: s.id}) "
            "WITH bs, s MATCH (e:Component {id: s.entry_point}) CREATE (bs)-[:ENTERS]->(e)",
            services=business_services,
        )
        tx.run(
            "UNWIND $services AS s MATCH (bs:BusinessService {id: s.id}) "
            "UNWIND s.does_not_call AS id MATCH (c:Component {id: id}) CREATE (bs)-[:DOES_NOT_CALL]->(c)",
            services=business_services,
        )
        tx.run(
            "UNWIND $services AS s MATCH (bs:BusinessService {id: s.id}) "
            "UNWIND s.noncritical AS n MATCH (c:Component {id: n.component}) "
            "CREATE (bs)-[:NONCRITICAL {reason: n.reason}]->(c)",
            services=business_services,
        )

    _run(uri, lambda session: session.execute_write(work))


def run_query(uri: str, cypher: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The rows of a read query, each as a dict."""
    return _run(uri, lambda session: session.execute_read(lambda tx: [dict(r) for r in tx.run(cypher, dict(params))]))


def _run(uri: str, action: Any) -> Any:
    try:
        with (
            GraphDatabase.driver(uri, connection_timeout=5, max_transaction_retry_time=2) as driver,
            driver.session() as session,
        ):
            return action(session)
    except (DriverError, Neo4jError, OSError) as exc:
        raise GraphDatabaseError(f"{uri}: {exc}") from exc
