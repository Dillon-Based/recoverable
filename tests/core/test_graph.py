"""`core.graph.build` and the `graph.json` model (AD-2, AD-5)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.graph import build, graph_schema
from recoverable.core.model.graph import Component, DeclaredEdge, Graph, Snapshot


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

    graph = build(_snapshot(components, edges), "plan", as_of)

    assert [c.id for c in graph.components] == ["api", "redis"]
    assert [(e.source, e.target) for e in graph.edges] == [("api", "redis"), ("redis", "api")]
    assert _bytes(graph) == _bytes(build(_snapshot(components[::-1], edges[::-1]), "plan", as_of))


@pytest.mark.p1
def test_the_document_has_the_ad_2_shape(as_of: datetime) -> None:
    offset = as_of.astimezone(timezone(timedelta(hours=-5)))

    document = json.loads(_bytes(build(_snapshot([_component("api")], [("api", "redis")]), "plan", offset)))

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
        build(_snapshot([], []), "plan", datetime(2026, 12, 7, 12))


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
