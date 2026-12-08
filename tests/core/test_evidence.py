"""Building Discovery Records and parsing their envelope (AD-6)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from recoverable.core.evidence import build_discovery_record, parse_record
from recoverable.core.model.control_map import ControlLink, ControlMap, Framework

pytestmark = pytest.mark.p0


@pytest.fixture
def graph_json(repo_root: Path) -> bytes:
    return (repo_root / "tests/fixtures/graph/graph.json").read_bytes()


def _link(control: str, record_kind: str = "discovery") -> ControlLink:
    return ControlLink(
        record_kind=record_kind,
        control=control,
        rationale="why",
        citation="where",
        verified_against={"source": "where", "date": date(2026, 12, 8)},
    )


@pytest.fixture
def control_map() -> ControlMap:
    links = (_link("fw:B"), _link("fw:A"), _link("fw:B"), _link("fw:C", "experiment"))
    return ControlMap(
        version="a" * 40,
        frameworks=(Framework(framework_id="fw", allowlist=("fw:A", "fw:B", "fw:C"), links=links),),
    )


@pytest.fixture
def build(graph_json, control_map, as_of, new_id):
    def _build(graph: bytes = graph_json, **overrides):
        arguments = {
            "record_id": new_id(),
            "run_id": new_id(),
            "as_of": as_of,
            "control_map": control_map,
        }
        return build_discovery_record(graph, **(arguments | overrides))

    return _build


def test_record_is_built_from_the_graph_and_the_control_map(build, graph_json, as_of):
    record = build()

    assert record.controls == ("fw:A", "fw:B")
    assert record.control_map_version == "a" * 40
    assert record.recorded_at == as_of
    assert record.body.as_of == datetime.fromisoformat("2026-12-07T11:30:00Z")
    assert record.body.basis == "state"
    assert record.body.component_count == 6
    assert record.body.unmanaged_resource_count == 1
    assert record.body.graph_sha256 == hashlib.sha256(graph_json).hexdigest()


def test_instants_are_converted_to_utc(build, as_of):
    record = build(as_of=as_of.astimezone(timezone(timedelta(hours=2))))

    assert record.recorded_at.utcoffset() == timedelta(0)
    assert record.model_dump(mode="json")["recorded_at"] == "2026-12-07T12:00:00Z"


@pytest.mark.parametrize(
    "field", ["schema_version", "basis", "as_of", "components", "unmanaged_resources"]
)
def test_graph_missing_a_field_is_refused(build, graph_json, field):
    graph = json.loads(graph_json)
    del graph[field]

    with pytest.raises(ValueError, match=field):
        build(json.dumps(graph).encode())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", 2),
        ("schema_version", "1"),
        ("schema_version", True),
        ("basis", "live"),
        ("as_of", "2026-12-07T11:30:00"),
        ("as_of", 1_780_000_000),
        ("as_of", "20261207"),
        ("as_of", "1780000000"),
        ("as_of", "2026-12-07T11Z"),
        ("as_of", "2026-12-07T13:30:00+02:00"),
        ("as_of", "0001-01-01T00:00:00+01:00"),
        ("components", {}),
        ("unmanaged_resources", None),
    ],
)
def test_graph_with_a_bad_field_is_refused(build, graph_json, field, value):
    graph = json.loads(graph_json) | {field: value}

    with pytest.raises(ValueError, match=field):
        build(json.dumps(graph).encode())


def test_graph_that_is_not_json_is_refused(build):
    with pytest.raises(ValueError, match="graph.json"):
        build(b"components: []")


@pytest.mark.parametrize("field", ["record_id", "run_id"])
@pytest.mark.parametrize("value", ["", "not-a-ulid", "8" + "0" * 25, "0" * 25 + "U"])
def test_non_ulid_id_is_refused(build, field, value):
    with pytest.raises(ValueError, match=field):
        build(**{field: value})


def test_naive_as_of_is_refused(build, as_of):
    with pytest.raises(ValueError, match="as_of"):
        build(as_of=as_of.replace(tzinfo=None))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", 2),
        ("schema_version", True),
        ("kind", "runbook"),
        ("controls", ["fw:B", "fw:A"]),
        ("controls", ["fw:A", "fw:A"]),
        ("extra", "x"),
        ("recorded_at", "20261207"),
        ("recorded_at", "2026-12-07T14:00:00+02:00"),
    ],
)
def test_parse_refuses_a_bad_envelope(build, field, value):
    envelope = build().model_dump(mode="json") | {field: value}

    with pytest.raises(ValueError, match=field):
        parse_record(json.dumps(envelope).encode())
