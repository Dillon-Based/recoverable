"""Turn a snapshot into the dependency graph; the only code that does (AD-2)."""

from __future__ import annotations

from datetime import datetime

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.graph import Basis, Component, Edge, Graph, Snapshot


def build(snapshot: Snapshot, basis: Basis, as_of: datetime) -> Graph:
    """The graph of `snapshot`: no repeats, no self-edges, every list sorted by id."""
    components = {component.id: component for component in snapshot.components}
    edges = sorted(
        {(edge.source, edge.target) for edge in snapshot.declared_edges if edge.source != edge.target}
    )
    return Graph(
        schema_version=1,
        basis=basis,
        as_of=as_of,
        components=tuple(components[component_id] for component_id in sorted(components)),
        edges=tuple(
            Edge.model_validate({"from": source, "to": target, "kind": "declared", "hidden_coupling": False})
            for source, target in edges
        ),
        dependencies=(),
        unmanaged_resources=(),
    )


def graph_schema() -> dict[str, object]:
    """The JSON Schema of `graph.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Graph.model_json_schema()}
