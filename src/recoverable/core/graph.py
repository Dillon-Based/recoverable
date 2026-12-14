"""Turn snapshots and traces into the dependency graph; the only code that does (AD-2)."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import datetime, timedelta

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.catalog import BusinessService
from recoverable.core.model.graph import (
    Basis,
    Dependency,
    Edge,
    Graph,
    Observed,
    ObservedEdge,
    Snapshot,
    Span,
    UnmanagedResource,
    UnmappedPeer,
)


class EntryPointNotFound(ValueError):
    """A Business Service's entry point is not a Component of the graph."""


class NoPeerTable(ValueError):
    """The snapshot does not say which addresses belong to which Component."""


class NoSpansInWindow(ValueError):
    """No CLIENT span starts in the window, so the traces show no calls either way."""


class IdleEntryPoint(ValueError):
    """An entry point made no call in the window, so the traces show only background calls from it."""


def observe(
    spans: Iterable[Span],
    snapshot: Snapshot,
    as_of: datetime,
    window: timedelta,
    *,
    entry_points: Collection[str] = (),
) -> Observed:
    """The calls of the CLIENT spans that start in the `window` up to `as_of`, in Component ids.

    A CLIENT span calls the service of each SERVER span that is its child, whenever that
    started, else the Component that owns its peer address. Each of `entry_points` must have
    made one of those calls: a service's own workers call others with no request to serve.
    Raises NoPeerTable, NoSpansInWindow and IdleEntryPoint.
    """
    if snapshot.peers is None:
        raise NoPeerTable("no table of peer addresses to Components")
    since = as_of - window
    spans = tuple(spans)
    calls = [span for span in spans if span.kind == "client" and since <= span.start <= as_of]
    if not calls:
        raise NoSpansInWindow(f"no CLIENT spans start in the {window} before {as_of.isoformat()}")
    idle = set(entry_points) - {span.service for span in calls}
    if idle:
        raise IdleEntryPoint(", ".join(sorted(idle)))

    served: dict[tuple[str, str], set[str]] = {}  # (trace, parent span) to the services that served it
    for span in spans:
        if span.kind == "server" and span.parent_span_id is not None:
            served.setdefault((span.trace_id, span.parent_span_id), set()).add(span.service)

    components = {component.id for component in snapshot.components}
    owners = {peer.address: peer.component for peer in snapshot.peers}
    edges: set[tuple[str, str]] = set()
    unmapped: set[tuple[str, str]] = set()
    for span in calls:
        # (the callee's name, whether that name is a Component's)
        callees = {(name, name in components) for name in served.get((span.trace_id, span.span_id), ())}
        if not callees and span.peer is not None:
            owner = owners.get(span.peer)
            # An address outside the table is never a Component, even one that reads like an id.
            callees = {(span.peer, False) if owner is None else (owner, owner in components)}
        for callee, is_component in callees:
            if is_component and callee == span.service:
                continue
            found = edges if is_component and span.service in components else unmapped
            found.add((span.service, callee))

    return Observed(
        schema_version=1,
        as_of=as_of,
        edges=tuple(ObservedEdge.model_validate({"from": a, "to": b}) for a, b in sorted(edges)),
        unmapped_peers=_unmapped_peers(unmapped),
    )


def _unmapped_peers(pairs: Iterable[tuple[str, str]]) -> tuple[UnmappedPeer, ...]:
    return tuple(UnmappedPeer.model_validate({"from": a, "peer": b}) for a, b in sorted(set(pairs)))


def build(
    snapshot: Snapshot,
    basis: Basis,
    as_of: datetime,
    business_services: Iterable[BusinessService],
    observed: Observed | None = None,
    unmanaged: Iterable[UnmanagedResource] = (),
) -> Graph:
    """The graph of `snapshot` and `observed`: no repeats, no self-edges, every list sorted by id.

    An Observed edge naming a Component the snapshot lacks is dropped.

    `dependencies` is sorted by Business Service, then Component. Raises EntryPointNotFound.
    """
    components = {component.id: component for component in snapshot.components}
    declared = {(edge.source, edge.target) for edge in snapshot.declared_edges if edge.source != edge.target}
    seen = {
        (edge.source, edge.target)
        for edge in (observed.edges if observed else ())
        if edge.source != edge.target and edge.source in components and edge.target in components
    }
    edges = sorted(declared | seen)
    return Graph(
        schema_version=1,
        basis=basis,
        as_of=as_of,
        components=tuple(components[component_id] for component_id in sorted(components)),
        edges=tuple(_edge(pair, pair in declared, pair in seen) for pair in edges),
        dependencies=_dependencies(business_services, set(components), edges),
        unmanaged_resources=tuple(unmanaged),
        unmapped_peers=_unmapped_peers(
            (peer.source, peer.peer) for peer in (observed.unmapped_peers if observed else ())
        ),
    )


def _edge(pair: tuple[str, str], declared: bool, observed: bool) -> Edge:
    """A hidden coupling is an edge the traces show and Terraform does not."""
    kind = "both" if declared and observed else "declared" if declared else "observed"
    return Edge.model_validate({"from": pair[0], "to": pair[1], "kind": kind, "hidden_coupling": kind == "observed"})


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


def critical_blast_radius(graph: Graph) -> dict[str, tuple[str, ...]]:
    """Each Component with a Critical Dependency, in id order, and the Business Services that critically depend on it.

    A Component no Business Service critically depends on is absent.
    """
    services: dict[str, set[str]] = {}
    for d in graph.dependencies:
        if d.critical:
            services.setdefault(d.component, set()).add(d.business_service)
    return {component: tuple(sorted(services[component])) for component in sorted(services)}


def concentration_risks(graph: Graph) -> tuple[str, ...]:
    """The Components that two or more Business Services critically depend on: a critical Blast Radius of two or more."""
    return tuple(component for component, services in critical_blast_radius(graph).items() if len(services) >= 2)


def graph_schema() -> dict[str, object]:
    """The JSON Schema of `graph.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Graph.model_json_schema()}


def observed_schema() -> dict[str, object]:
    """The JSON Schema of `observed.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Observed.model_json_schema()}
