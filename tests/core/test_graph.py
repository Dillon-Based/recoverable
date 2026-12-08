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
from recoverable.core.catalog import business_services
from recoverable.core.graph import (
    EntryPointNotFound,
    blast_radius,
    build,
    concentration_risks,
    graph_schema,
)
from recoverable.core.model.graph import BusinessService, Component, DeclaredEdge, Graph, Snapshot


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
    }


@pytest.mark.p1
def test_a_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValidationError):
        build(_snapshot([], []), "plan", datetime(2026, 12, 7, 12), [])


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
    return business_services(load_catalog(repo_root / "services.yaml"))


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
    return BusinessService(
        id=service_id,
        entry_point=entry_point,
        does_not_call=frozenset(does_not_call),
        noncritical_reasons=noncritical or {},
    )


@pytest.mark.p0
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
