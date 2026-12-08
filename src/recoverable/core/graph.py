"""Turn a snapshot into the dependency graph; the only code that does (AD-2)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.graph import (
    Basis,
    BusinessService,
    Component,
    Dependency,
    Edge,
    Graph,
    Snapshot,
)


class EntryPointNotFound(ValueError):
    """A Business Service's entry point is not a Component of the graph."""


def build(
    snapshot: Snapshot, basis: Basis, as_of: datetime, business_services: Iterable[BusinessService]
) -> Graph:
    """The graph of `snapshot`: no repeats, no self-edges, every list sorted by id.

    `dependencies` is sorted by Business Service, then Component. Raises EntryPointNotFound.
    """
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
        dependencies=_dependencies(business_services, set(components), edges),
        unmanaged_resources=(),
    )


def _dependencies(
    business_services: Iterable[BusinessService], components: set[str], edges: list[tuple[str, str]]
) -> tuple[Dependency, ...]:
    """Every Component reachable from each entry point, critical unless the catalog says why not."""
    callees: dict[str, list[str]] = {}
    for source, target in edges:
        callees.setdefault(source, []).append(target)
    dependencies: list[Dependency] = []
    for service in sorted(business_services, key=lambda item: item.id):
        if service.entry_point not in components:
            raise EntryPointNotFound(
                f"services.{service.id}.entry_point: Component {service.entry_point!r} is not in the graph"
            )
        reached = {service.entry_point}
        pending = [service.entry_point]
        while pending:
            for callee in callees.get(pending.pop(), ()):
                if callee not in reached and callee not in service.does_not_call:
                    reached.add(callee)
                    pending.append(callee)
        dependencies.extend(
            Dependency(
                business_service=service.id,
                component=component,
                critical=component not in service.noncritical_reasons,
                noncritical_reason=service.noncritical_reasons.get(component),
            )
            for component in sorted(reached)
        )
    return tuple(dependencies)


def blast_radius(graph: Graph, component: str) -> tuple[str, ...]:
    """The Business Services that depend on `component`, critically or not."""
    return tuple(sorted({d.business_service for d in graph.dependencies if d.component == component}))


def concentration_risks(graph: Graph) -> tuple[str, ...]:
    """The Components that two or more Business Services critically depend on."""
    critical = Counter(d.component for d in graph.dependencies if d.critical)
    return tuple(sorted(component for component, count in critical.items() if count >= 2))


def graph_schema() -> dict[str, object]:
    """The JSON Schema of `graph.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Graph.model_json_schema()}
