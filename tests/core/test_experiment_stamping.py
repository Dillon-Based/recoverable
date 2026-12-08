"""Building Experiment Records and stamping them from the Control Map (AD-5, AD-6)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from types import MappingProxyType

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records, write_record
from recoverable.core.evidence import build_discovery_record, build_experiment_record
from recoverable.core.model.control_map import ControlLink, ControlMap, Framework
from tests import builders

pytestmark = pytest.mark.p0

TESTING = ("dora:Art.24", "dora:Art.25")
RECOVERY = ("nist-csf-2.0:RC.RP", "pra-fca:PRA-OR-5.1", "pra-fca:SYSC-15A.5.3")
THIRD_PARTY = (*TESTING, "dora:Art.28", *RECOVERY)
OTHER = (*TESTING, *RECOVERY)


def _result(business_service: str, component: str = "redis", **overrides) -> dict:
    return {
        "business_service": business_service,
        "component": component,
        "disruption_duration_s": 12.5,
        "impact_tolerance_s": builders.STARTING_IMPACT_TOLERANCE_S,
        "aborted": False,
        "passed": True,
    } | overrides


TIMELINE = [{"offset_s": 0.0, "ok": False, "status": None}]


@pytest.fixture
def graph_json(repo_root: Path) -> bytes:
    return (repo_root / "tests/fixtures/graph/graph.json").read_bytes()


@pytest.fixture
def control_map(repo_root: Path) -> ControlMap:
    return load_control_map(repo_root / "controls")


@pytest.fixture
def build(graph_json, control_map, as_of, new_id):
    def _build(graph: bytes = graph_json, **overrides):
        arguments = {
            "target_component": "redis",
            "fault_type": "task-stop",
            "mechanism": "fis",
            "started_at": as_of - timedelta(minutes=5),
            "ended_at": as_of - timedelta(minutes=1),
            "aborted": False,
            "results": [_result("make-a-payment")],
            "probe_timelines": {"make-a-payment": TIMELINE},
            "record_id": new_id(),
            "run_id": new_id(),
            "as_of": as_of,
            "control_map": control_map,
        }
        return build_experiment_record(graph, **(arguments | overrides))

    return _build


@pytest.mark.parametrize(
    ("target", "controls"), [("card-network", THIRD_PARTY), ("redis", OTHER)]
)
def test_record_is_stamped_and_loads_back_equal(build, control_map, tmp_path, target, controls):
    record = build(target_component=target, results=[_result("make-a-payment", target)])

    write_record(tmp_path / "ledger", record)

    assert load_records(tmp_path / "ledger") == [record]
    assert record.controls == controls
    assert record.control_map_version == control_map.version


def test_discovery_record_gains_no_experiment_controls(graph_json, control_map, as_of, new_id):
    record = build_discovery_record(
        graph_json, record_id=new_id(), run_id=new_id(), as_of=as_of, control_map=control_map
    )

    assert record.controls == (
        "nist-csf-2.0:ID.AM",
        "pra-fca:PRA-OR-2.1",
        "pra-fca:PRA-OR-4.1",
        "pra-fca:SYSC-15A.2.1",
        "pra-fca:SYSC-15A.4.1",
    )


@pytest.mark.parametrize(("target", "control"), [("card-network", "fw:T"), ("redis", "fw:F")])
def test_condition_selects_links_by_the_target(build, target, control):
    links = tuple(
        ControlLink(
            record_kind="experiment",
            control=name,
            rationale="why",
            citation="where",
            verified_against={"source": "where", "date": date(2026, 12, 8)},
            when={"third_party_target": value},
        )
        for name, value in (("fw:T", True), ("fw:F", False))
    )
    framework = Framework(framework_id="fw", allowlist=("fw:F", "fw:T"), links=links)
    control_map = ControlMap(version="a" * 40, frameworks=(framework,))

    record = build(target_component=target, control_map=control_map)

    assert record.controls == (control,)


def test_results_are_ordered_by_business_service_then_component(build):
    results = [
        _result("view-balance", "api"),
        _result("make-a-payment", "redis"),
        _result("make-a-payment", "api"),
    ]
    timelines = {"view-balance": TIMELINE, "make-a-payment": TIMELINE}

    record = build(results=results, probe_timelines=timelines)

    assert [(r.business_service, r.component) for r in record.body.results] == [
        ("make-a-payment", "api"),
        ("make-a-payment", "redis"),
        ("view-balance", "api"),
    ]


def test_any_mapping_is_accepted(build):
    record = build(
        results=(MappingProxyType(_result("make-a-payment")),),
        probe_timelines=MappingProxyType(
            {"make-a-payment": (MappingProxyType(TIMELINE[0]),)}
        ),
    )

    assert record.body.probe_timelines["make-a-payment"][0].status is None


def test_unknown_target_is_refused(build):
    with pytest.raises(ValueError, match="target_component"):
        build(target_component="kafka")


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"schema_version": 2}, "schema_version"),
        ({"schema_version": True}, "schema_version"),
        ({"components": [{"third_party": False}]}, "id"),
        ({"components": [{"id": "redis"}]}, "third_party"),
        ({"components": [{"id": "redis", "third_party": "false"}]}, "third_party"),
    ],
)
def test_bad_graph_is_refused(build, graph_json, change, field):
    graph = json.dumps(json.loads(graph_json) | change).encode()

    with pytest.raises(ValueError, match=rf"graph\.json: [\s\S]*{field}"):
        build(graph)


def test_graph_that_is_not_json_is_refused(build):
    with pytest.raises(ValueError, match=r"graph\.json"):
        build(b"components: []")


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"fault_type": ""}, "fault_type"),
        ({"mechanism": ""}, "mechanism"),
        ({"aborted": "no"}, "aborted"),
        ({"results": None}, "results"),
        ({"results": [None]}, "results"),
        ({"results": [{}]}, "business_service"),
        ({"results": [_result("make-a-payment", aborted=True)]}, "passed"),
        ({"probe_timelines": {}}, "probe_timelines"),
        ({"probe_timelines": {"make-a-payment": []}}, "probe_timelines"),
        ({"probe_timelines": {"make-a-payment": None}}, "probe_timelines"),
        ({"record_id": "not-a-ulid"}, "record_id"),
        ({"run_id": "not-a-ulid"}, "run_id"),
    ],
)
def test_bad_body_is_refused(build, overrides, field):
    with pytest.raises(ValueError, match=field):
        build(**overrides)


@pytest.mark.parametrize("field", ["started_at", "ended_at", "as_of"])
def test_naive_instant_is_refused(build, as_of, field):
    with pytest.raises(ValueError, match=field):
        build(**{field: as_of.replace(tzinfo=None)})
