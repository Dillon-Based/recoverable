"""`core.graph.build` and the `graph.json` model (AD-2, AD-5)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from recoverable.adapters.catalog import load_catalog
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.catalog import parse_catalog
from recoverable.core.graph import (
    EntryPointNotFound,
    IdleEntryPoint,
    NoPeerTable,
    NoSpansInWindow,
    blast_radius,
    build,
    concentration_risks,
    critical_blast_radius,
    graph_schema,
    observe,
    observed_schema,
)
from recoverable.core.model.catalog import BusinessService
from recoverable.core.model.graph import (
    Component,
    DeclaredEdge,
    Graph,
    Observed,
    PeerComponent,
    Snapshot,
    Span,
)
from tests import builders


def _component(component_id: str, *, entry_point: bool = False) -> Component:
    return Component(id=component_id, third_party=False, entry_point=entry_point)


def _snapshot(components: list[Component], edges: list[tuple[str, str]]) -> Snapshot:
    return Snapshot(
        components=tuple(components),
        declared_edges=tuple(DeclaredEdge(source=a, target=b) for a, b in edges),
    )


def _bytes(graph: Graph) -> bytes:
    return canonical_json_bytes(graph.model_dump(mode="json", by_alias=True))


@pytest.mark.p0
def test_input_order_and_repeats_do_not_change_the_graph(as_of: datetime) -> None:
    components = [_component("redis"), _component("api", entry_point=True)]
    edges = [("redis", "api"), ("api", "redis"), ("api", "redis"), ("api", "api")]

    graph = build(_snapshot(components, edges), "plan", as_of, [])

    assert [c.id for c in graph.components] == ["api", "redis"]
    assert [(e.source, e.target) for e in graph.edges] == [("api", "redis"), ("redis", "api")]
    assert _bytes(graph) == _bytes(build(_snapshot(components[::-1], edges[::-1]), "plan", as_of, []))


@pytest.mark.p1
def test_the_document_has_the_ad_2_shape(as_of: datetime) -> None:
    offset = as_of.astimezone(timezone(timedelta(hours=-5)))

    document = json.loads(_bytes(build(_snapshot([_component("api")], [("api", "redis")]), "plan", offset, [])))

    assert document == {
        "schema_version": 1,
        "basis": "plan",
        "as_of": "2026-12-07T12:00:00Z",
        "components": [{"id": "api", "third_party": False, "entry_point": False}],
        "edges": [{"from": "api", "to": "redis", "kind": "declared", "hidden_coupling": False}],
        "dependencies": [],
        "unmanaged_resources": [],
        "unmapped_peers": [],
    }


@pytest.mark.p1
def test_a_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValidationError):
        build(_snapshot([], []), "plan", datetime(2026, 12, 7, 12), [])  # noqa: DTZ001 - naive on purpose: it is refused


@pytest.mark.p0
def test_the_hand_written_example_matches_the_model_and_schema(graph_json: bytes) -> None:
    graph = Graph.model_validate_json(graph_json)

    assert _bytes(graph) == graph_json
    Draft202012Validator(graph_schema()).validate(json.loads(graph_json))


@pytest.mark.p1
def test_an_edge_cannot_be_written_by_field_name(graph_json: bytes) -> None:
    document = json.loads(graph_json)
    edge = document["edges"][0]
    edge["source"], edge["target"] = edge.pop("from"), edge.pop("to")

    with pytest.raises(ValidationError):
        Graph.model_validate_json(json.dumps(document))


def _catalog_services(repo_root: Path) -> tuple[BusinessService, ...]:
    return tuple(parse_catalog(load_catalog(repo_root / "services.yaml")).services.values())


def _estate(
    graph_json: bytes,
    services: tuple[BusinessService, ...],
    as_of: datetime,
    *extra_edges: tuple[str, str],
) -> Graph:
    """The hand-written estate's Components and edges, built again for `services`."""
    example = Graph.model_validate_json(graph_json)
    edges = [(e.source, e.target) for e in example.edges] + list(extra_edges)
    known = {c.id for c in example.components}
    added = [_component(c) for c in sorted({b for _, b in extra_edges} - known)]
    return build(_snapshot([*example.components, *added], edges), "plan", as_of, services)


def _service(
    entry_point: str = "api",
    *,
    does_not_call: tuple[str, ...] = (),
    noncritical: dict[str, str] | None = None,
    service_id: str = "make-a-payment",
) -> BusinessService:
    return builders.business_service(
        service_id,
        entry_point=entry_point,
        does_not_call=dict.fromkeys(does_not_call, "not called"),
        noncritical=noncritical,
    )


@pytest.mark.p0
@pytest.mark.covers("3.2:AC-1")
def test_the_committed_catalog_gives_the_hand_written_dependencies(
    graph_json: bytes, repo_root: Path, as_of: datetime
) -> None:
    services = _catalog_services(repo_root)

    graph = _estate(graph_json, services, as_of)

    assert graph.dependencies == Graph.model_validate_json(graph_json).dependencies
    assert _bytes(graph) == _bytes(_estate(graph_json, services[::-1], as_of))


@pytest.mark.p1
def test_blast_radius_and_concentration_risks_of_the_estate(
    graph_json: bytes, repo_root: Path, as_of: datetime
) -> None:
    graph = _estate(graph_json, _catalog_services(repo_root), as_of)

    assert blast_radius(graph, "postgres") == ("make-a-payment", "view-balance")
    assert blast_radius(graph, "redis") == ("make-a-payment",)
    assert concentration_risks(graph) == ("api", "ledger-svc", "postgres")
    assert [c.id for c in graph.components if c.third_party] == ["card-network"]
    assert "card-network" not in concentration_risks(graph)
    assert critical_blast_radius(graph) == {
        "api": ("make-a-payment", "view-balance"),
        "card-network": ("make-a-payment",),
        "ledger-svc": ("make-a-payment", "view-balance"),
        "payments-svc": ("make-a-payment",),
        "postgres": ("make-a-payment", "view-balance"),
        "redis": ("make-a-payment",),
    }


@pytest.mark.p0
def test_a_new_component_is_a_dependency_of_both_business_services(
    graph_json: bytes, repo_root: Path, as_of: datetime
) -> None:
    graph = _estate(graph_json, _catalog_services(repo_root), as_of, ("api", "config-svc"))

    assert blast_radius(graph, "config-svc") == ("make-a-payment", "view-balance")
    assert all(d.critical for d in graph.dependencies if d.component == "config-svc")
    assert "config-svc" in concentration_risks(graph)


@pytest.mark.p1
def test_a_non_critical_dependency_stays_in_the_blast_radius_but_not_the_risk(
    graph_json: bytes, as_of: datetime
) -> None:
    services = (
        _service(noncritical={"ledger-svc": "Fallback available"}),
        _service(service_id="view-balance", does_not_call=("payments-svc",)),
    )

    graph = _estate(graph_json, services, as_of)

    marked = [d for d in graph.dependencies if not d.critical]
    assert [(d.business_service, d.component, d.noncritical_reason) for d in marked] == [
        ("make-a-payment", "ledger-svc", "Fallback available")
    ]
    assert blast_radius(graph, "ledger-svc") == ("make-a-payment", "view-balance")
    assert critical_blast_radius(graph)["ledger-svc"] == ("view-balance",)
    assert concentration_risks(graph) == ("api", "postgres")


@pytest.mark.p1
def test_a_cycle_ends_with_each_component_once(as_of: datetime) -> None:
    components = [_component("api"), _component("redis")]
    snapshot = _snapshot(components, [("api", "redis"), ("redis", "api")])

    graph = build(snapshot, "plan", as_of, [_service()])

    assert [d.component for d in graph.dependencies] == ["api", "redis"]


@pytest.mark.p1
def test_one_business_service_is_no_concentration_risk(graph_json: bytes, as_of: datetime) -> None:
    graph = _estate(graph_json, (_service(),), as_of)

    assert concentration_risks(graph) == ()
    assert blast_radius(graph, "no-such-component") == ()


@pytest.mark.p1
def test_an_entry_point_outside_the_graph_is_refused(as_of: datetime) -> None:
    with pytest.raises(EntryPointNotFound, match=r"services\.make-a-payment\.entry_point"):
        build(_snapshot([_component("redis")], []), "plan", as_of, [_service()])


WINDOW = timedelta(minutes=15)


def _span(
    service: str,
    kind: str,
    start: datetime,
    span_id: str = "c1",
    *,
    parent: str | None = None,
    peer: str | None = None,
    trace: str = "t1",
) -> Span:
    return Span(
        trace_id=trace, span_id=span_id, parent_span_id=parent, kind=kind, service=service, peer=peer, start=start
    )


def _traced_estate(
    *declared: tuple[str, str], peers: tuple[tuple[str, str], ...] = (("db.host", "postgres"),)
) -> Snapshot:
    components = [_component(c) for c in ("api", "ledger-svc", "postgres")]
    return _snapshot(components, list(declared)).model_copy(
        update={"peers": tuple(PeerComponent(address=a, component=c) for a, c in peers)}
    )


def _observed(observed: Observed) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    return (
        [(e.source, e.target) for e in observed.edges],
        [(p.source, p.peer) for p in observed.unmapped_peers],
    )


@pytest.mark.p1
def test_a_client_span_calls_its_child_server_before_its_peer_address(as_of: datetime) -> None:
    spans = [
        _span("api", "client", as_of, "c1", peer="db.host"),
        _span("ledger-svc", "server", as_of, "s1", parent="c1"),
        # Same parent id in another trace: not a child.
        _span("api", "server", as_of, "s2", parent="c2", trace="t2"),
        _span("ledger-svc", "client", as_of, "c2", peer="db.host"),
    ]

    observed = observe(spans, _traced_estate(), as_of, WINDOW)

    assert _observed(observed) == ([("api", "ledger-svc"), ("ledger-svc", "postgres")], [])


@pytest.mark.p1
@pytest.mark.parametrize(
    ("spans", "unmapped"),
    [
        ([("api", "client", None, "mystery.host")], [("api", "mystery.host")]),
        # Reads like a Component id, but only the table or a child span names a Component.
        ([("api", "client", None, "ledger-svc")], [("api", "ledger-svc")]),
        ([("batch", "client", None, "db.host")], [("batch", "postgres")]),
        ([("api", "client", None, None), ("stranger", "server", "c0", None)], [("api", "stranger")]),
        ([("api", "client", None, "cache.host")], [("api", "redis")]),
    ],
    ids=["unknown-address", "id-like-address", "unknown-caller", "unknown-server", "table-names-no-component"],
)
def test_an_end_that_is_no_component_is_an_unmapped_peer(
    as_of: datetime, spans: list[tuple[str, str, str | None, str | None]], unmapped: list[tuple[str, str]]
) -> None:
    traced = [
        _span(service, kind, as_of, f"c{index}", parent=parent, peer=peer)
        for index, (service, kind, parent, peer) in enumerate(spans)
    ]
    snapshot = _traced_estate(peers=(("db.host", "postgres"), ("cache.host", "redis")))

    observed = observe(traced, snapshot, as_of, WINDOW)

    assert _observed(observed) == ([], unmapped)
    graph = build(snapshot, "plan", as_of, [], observed)
    assert [c.id for c in graph.components] == ["api", "ledger-svc", "postgres"]
    assert graph.edges == ()
    assert [(p.source, p.peer) for p in graph.unmapped_peers] == unmapped


@pytest.mark.p1
def test_a_non_component_calling_its_own_name_is_still_listed(as_of: datetime) -> None:
    spans = [
        _span("unknown_service", "client", as_of, "c1"),
        _span("unknown_service", "server", as_of, "s1", parent="c1"),
    ]

    observed = observe(spans, _traced_estate(), as_of, WINDOW)

    assert _observed(observed) == ([], [("unknown_service", "unknown_service")])


@pytest.mark.p1
def test_other_spans_self_calls_and_nameless_calls_make_no_edge(as_of: datetime) -> None:
    spans = [
        _span("api", "other", as_of, "o1", peer="db.host"),
        _span("api", "server", as_of, "s1", peer="db.host"),
        _span("api", "client", as_of, "c1"),
        _span("api", "client", as_of, "c2"),
        _span("api", "server", as_of, "s2", parent="c2"),
    ]

    assert _observed(observe(spans, _traced_estate(), as_of, WINDOW)) == ([], [])


@pytest.mark.p1
def test_only_calls_starting_in_the_window_count(as_of: datetime) -> None:
    tick = timedelta(microseconds=1)
    spans = [
        _span("api", "client", as_of - WINDOW - tick, "c1", peer="too.old"),
        _span("api", "client", as_of - WINDOW, "c2", peer="first"),
        _span("api", "client", as_of, "c3", peer="last"),
        _span("api", "client", as_of + tick, "c4", peer="too.new"),
    ]

    observed = observe(spans, _traced_estate(), as_of, WINDOW)

    assert [p.peer for p in observed.unmapped_peers] == ["first", "last"]
    with pytest.raises(NoSpansInWindow):
        observe([spans[0], spans[3]], _traced_estate(), as_of, WINDOW)


@pytest.mark.p1
def test_a_window_with_spans_but_no_client_span_has_no_calls(as_of: datetime) -> None:
    spans = [
        _span("api", "server", as_of, "s1"),
        _span("api", "other", as_of, "o1"),
        _span("api", "client", as_of - WINDOW - timedelta(seconds=1), "c1", peer="db.host"),
    ]

    with pytest.raises(NoSpansInWindow, match="CLIENT"):
        observe(spans, _traced_estate(), as_of, WINDOW)


@pytest.mark.p1
@pytest.mark.parametrize("offset", [-WINDOW - timedelta(seconds=1), timedelta(seconds=1)], ids=["before", "after"])
def test_a_calls_child_server_span_may_start_outside_the_window(as_of: datetime, offset: timedelta) -> None:
    spans = [
        _span("api", "client", as_of, "c1", peer="ledger.host"),
        _span("ledger-svc", "server", as_of + offset, "s1", parent="c1"),
    ]

    observed = observe(spans, _traced_estate(), as_of, WINDOW)

    assert _observed(observed) == ([("api", "ledger-svc")], [])


@pytest.mark.p1
def test_observing_needs_the_peer_table(as_of: datetime) -> None:
    with pytest.raises(NoPeerTable):
        observe([_span("api", "client", as_of)], _snapshot([], []), as_of, WINDOW)


# Out of order, repeated, a self-call and a Component the plan no longer has.
OBSERVED_EDGES = (
    ("api", "postgres"),
    ("api", "postgres"),
    ("api", "ledger-svc"),
    ("api", "api"),
    ("api", "config-svc"),
    ("config-svc", "postgres"),
)
UNMAPPED_PEERS = (("api", "z"), ("api", "a"), ("api", "z"))


def _observed_document(edges=OBSERVED_EDGES, peers=UNMAPPED_PEERS, as_of: str = "2026-12-07T11:00:00Z") -> Observed:
    """An Observed document in its wire shape, built from (from, to) and (from, peer) pairs."""
    return Observed.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "as_of": as_of,
                "edges": [{"from": a, "to": b} for a, b in edges],
                "unmapped_peers": [{"from": a, "peer": p} for a, p in peers],
            }
        )
    )


def _merged_graph(as_of: datetime):
    snapshot = _traced_estate(("api", "ledger-svc"), ("ledger-svc", "api"))
    return build(snapshot, "plan", as_of, [_service()], _observed_document())


@pytest.mark.p0
def test_declared_and_observed_edges_merge_and_every_edge_is_reachable(as_of: datetime) -> None:
    graph = _merged_graph(as_of)

    assert [(e.source, e.target, e.kind, e.hidden_coupling) for e in graph.edges] == [
        ("api", "ledger-svc", "both", False),
        ("api", "postgres", "observed", True),
        ("ledger-svc", "api", "declared", False),
    ]
    assert [d.component for d in graph.dependencies] == ["api", "ledger-svc", "postgres"]


@pytest.mark.p1
def test_unmapped_peers_are_deduplicated_and_sorted(as_of: datetime) -> None:
    assert [p.peer for p in _merged_graph(as_of).unmapped_peers] == ["a", "z"]


@pytest.mark.p1
def test_the_merged_graph_carries_the_build_time(as_of: datetime) -> None:
    assert _merged_graph(as_of).as_of == as_of


@pytest.mark.p1
def test_an_observed_document_validates_against_its_schema() -> None:
    Draft202012Validator(observed_schema()).validate(_observed_document().model_dump(mode="json", by_alias=True))


@pytest.mark.p1
def test_background_calls_do_not_stand_in_for_an_entry_point(as_of: datetime) -> None:
    worker = _span("payments-svc", "client", as_of, "c1", peer="card.host")
    stale = _span("api", "client", as_of - WINDOW - timedelta(seconds=1), "c2", peer="ledger.host")
    request = _span("api", "client", as_of, "c3", peer="ledger.host")

    with pytest.raises(IdleEntryPoint, match="api"):
        observe([worker, stale], _traced_estate(), as_of, WINDOW, entry_points={"api"})

    observe([worker, request], _traced_estate(), as_of, WINDOW, entry_points={"api"})
