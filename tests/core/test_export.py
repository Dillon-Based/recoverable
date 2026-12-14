"""`core.export` and `core.report`: the site-data export and the page rendered from it."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_sli_points, load_slos
from recoverable.core.catalog import parse_catalog
from recoverable.core.evidence import control_statuses
from recoverable.core.export import build, site_data_schema, to_bytes
from recoverable.core.model.catalog import MissingDependencies
from recoverable.core.model.graph import Graph
from recoverable.core.slo import evaluate, parse_points, points_to_bytes
from tests import builders

pytestmark = pytest.mark.p1

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
GRAPH = Graph.model_validate_json((ROOT / "tests/fixtures/discovery/graph.json").read_bytes())
CATALOG = parse_catalog(load_catalog(ROOT / "tests/fixtures/services-180.yaml"))
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
CONTROL_MAP = load_control_map(ROOT / "controls")


@pytest.mark.covers("7.1:AC-1")
def test_one_failed_ledger_gives_8_of_9():
    data = build(GRAPH, CATALOG, load_records(LEDGER), AS_OF, control_map=CONTROL_MAP)
    assert data.coverage.text == "8/9"
    assert {s.id: s.coverage.text for s in data.business_services} == {"make-a-payment": "5/6", "view-balance": "3/3"}
    failing = [(s.id, d.component) for s in data.business_services for d in s.dependencies if d.status == "Failing"]
    assert failing == [("make-a-payment", "card-network")]
    assert [s.id for s in data.business_services] == sorted(s.id for s in data.business_services)


@pytest.mark.covers("7.1:AC-3")
def test_empty_ledger_is_all_untested():
    data = build(GRAPH, CATALOG, [], AS_OF, control_map=CONTROL_MAP)
    assert data.coverage.text == "0/9"
    assert all(d.status == "Untested" and d.evidence is None for s in data.business_services for d in s.dependencies)


def test_catalog_service_without_dependencies_is_refused():
    catalog = builders.catalog(*CATALOG.services.values(), builders.business_service("ghost-service"))
    with pytest.raises(MissingDependencies, match="ghost-service"):
        build(GRAPH, catalog, [], AS_OF, control_map=CONTROL_MAP)


@pytest.mark.covers("7.1:AC-4", "7.1:AC-5")
def test_export_is_deterministic_and_matches_schema():
    first = to_bytes(build(GRAPH, CATALOG, load_records(LEDGER), AS_OF, control_map=CONTROL_MAP))
    assert first == to_bytes(build(GRAPH, CATALOG, load_records(LEDGER), AS_OF, control_map=CONTROL_MAP))
    jsonschema.validate(json.loads(first), site_data_schema())
    assert first.endswith(b"\n") and json.loads(first)["coverage"] == {"passing": 8, "text": "8/9", "total": 9}


@pytest.mark.covers("7.1:AC-5", "8.2:verify", "8.3:verify")
def test_schema_file_is_committed_and_current():
    from recoverable.core.schemas import schema_files

    committed = (ROOT / "schemas/site-data.schema.json").read_bytes()
    assert committed == schema_files()["site-data.schema.json"]


def _export_json():
    return json.loads(to_bytes(build(GRAPH, CATALOG, load_records(LEDGER), AS_OF, control_map=CONTROL_MAP)))


@pytest.mark.covers("8.2:verify")
def test_components_and_edges_equal_the_graph():
    doc = _export_json()
    assert [(c["id"], c["third_party"], c["entry_point"]) for c in doc["components"]] == [
        (c.id, c.third_party, c.entry_point) for c in sorted(GRAPH.components, key=lambda c: c.id)
    ]
    assert doc["edges"] == [e.model_dump(by_alias=True) for e in GRAPH.edges]


@pytest.mark.covers("8.2:verify")
def test_blast_radius_per_component():
    radius = {c["id"]: c["blast_radius"] for c in _export_json()["components"]}
    assert radius["postgres"] == ["make-a-payment", "view-balance"]
    assert radius["redis"] == ["make-a-payment"]
    assert {c["id"] for c in _export_json()["components"] if c["third_party"]} == {"card-network"}


def _reachable(callees: dict[str, list[str]], entry_point: str, blocked: set[str]) -> set[str]:
    """Components reachable from `entry_point` along `callees`, never entering `blocked`."""
    seen, pending = {entry_point}, [entry_point]
    while pending:
        for nxt in callees.get(pending.pop(), ()):
            if nxt not in seen and nxt not in blocked:
                seen.add(nxt)
                pending.append(nxt)
    return seen


@pytest.mark.covers("8.2:verify")
def test_blast_radius_matches_an_independent_walk_of_the_edges():
    """P2-013: recompute each Blast Radius from the edges and entry points alone."""
    doc = _export_json()
    callees: dict[str, list[str]] = {}
    for edge in doc["edges"]:
        callees.setdefault(edge["from"], []).append(edge["to"])
    reach = {
        service_id: _reachable(callees, service.entry_point, set(service.does_not_call))
        for service_id, service in CATALOG.services.items()
    }

    assert [c["id"] for c in doc["components"]] == [c.id for c in GRAPH.components]
    for component in doc["components"]:
        expected = sorted(s for s, seen in reach.items() if component["id"] in seen)
        assert component["blast_radius"] == expected, component["id"]


@pytest.mark.covers("8.2:verify")
def test_hidden_coupling_is_marked():
    hidden = [(e["from"], e["to"]) for e in _export_json()["edges"] if e["hidden_coupling"]]
    assert hidden == [("payments-svc", "postgres")]


def _controls(ledger: str) -> dict[str, dict]:
    records = load_records(ROOT / "tests/fixtures/ledgers" / ledger)
    doc = json.loads(to_bytes(build(GRAPH, CATALOG, records, AS_OF, control_map=CONTROL_MAP)))
    jsonschema.validate(doc, site_data_schema())
    return {c["id"]: c for c in doc["controls"]}


@pytest.mark.covers("8.3:verify")
def test_recent_and_old_records_export_evidenced_and_lapsed():
    """P2-015: records 30 days old evidence their Controls; 120 days old have lapsed."""
    recent, old = _controls("records-30-days-old"), _controls("records-120-days-old")
    assert {c["status"] for c in recent.values()} == {"Evidenced", "No Evidence"}
    evidenced = {i for i, c in recent.items() if c["status"] == "Evidenced"}
    assert evidenced and {i for i, c in old.items() if c["status"] == "Lapsed"} == evidenced
    sample = recent[min(evidenced)]
    assert sample["record_ids"] and sample["latest_recorded_at"] == "2026-11-07T12:00:00Z"
    assert old[min(evidenced)]["latest_recorded_at"] == "2026-08-09T12:00:00Z"


@pytest.mark.covers("8.3:verify")
def test_a_control_without_records_exports_no_evidence():
    controls = _controls("framework-without-records")
    none = [c for c in controls.values() if c["status"] == "No Evidence"]
    assert none and all(c["record_ids"] == [] and c["latest_recorded_at"] is None for c in none)
    assert all(c["id"].startswith(f"{c['framework']}:") for c in controls.values())


@pytest.mark.parametrize("ledger", ["records-30-days-old", "records-120-days-old", "framework-without-records"])
@pytest.mark.covers("8.3:verify")
def test_controls_equal_core_evidence_control_statuses(ledger):
    """P1-007: the export adds nothing and drops nothing from core.evidence."""
    records = load_records(ROOT / "tests/fixtures/ledgers" / ledger)
    expected = control_statuses(records, control_map=CONTROL_MAP, as_of=AS_OF)
    assert [(c["id"], c["status"], tuple(c["record_ids"])) for c in _controls(ledger).values()] == [
        (r.control, r.status.value, r.record_ids) for r in expected
    ]


SLO_AS_OF = datetime(2026, 12, 12, 12, tzinfo=UTC)
SLOS = load_slos(ROOT / "slo/slos.yaml").slos
SEEDED = load_sli_points(ROOT / "slo/sli")


def _slos(points, as_of=SLO_AS_OF):
    return build(GRAPH, CATALOG, [], as_of, control_map=CONTROL_MAP, slos=SLOS, points=points).slos


def test_slos_equal_core_slo_on_the_seeded_files():
    views = _slos(SEEDED)
    statuses = evaluate(SLOS, SEEDED, SLO_AS_OF)
    assert [v.id for v in views] == [s.id for s in SLOS]
    assert [(v.id, v.name, v.target, v.attainment, v.remaining_budget, v.seeded) for v in views] == [
        (d.id, d.name, s.target, s.attainment, s.remaining_budget, s.seeded)
        for d, s in zip(SLOS, statuses, strict=True)
    ]
    assert all(v.seeded and v.attainment < 1 and v.remaining_budget > 0 for v in views)


def test_a_real_day_without_seeded_files_is_not_seeded():
    real = [p.model_copy(update={"seeded": False}) for p in SEEDED if p.day == date(2026, 12, 12)]
    assert real
    assert [v.seeded for v in _slos(real)] == [False, False, False]


def test_no_points_is_null_attainment_and_full_budget():
    views = _slos(())
    assert {v.id: (v.attainment, v.remaining_budget, v.seeded) for v in views} == {
        slo.id: (None, 1.0, False) for slo in SLOS
    }


def test_slos_are_additive_and_schema_version_stays_one():
    document = json.loads(
        to_bytes(build(GRAPH, CATALOG, [], SLO_AS_OF, control_map=CONTROL_MAP, slos=SLOS, points=SEEDED))
    )
    assert document["schema_version"] == 1
    jsonschema.validate(document, site_data_schema())
    assert [s["id"] for s in document["slos"]] == [s.id for s in SLOS]


def test_seeded_files_are_28_consecutive_canonical_seeded_days():
    seeded_days = [str(date(2026, 11, 15) + timedelta(days=n)) for n in range(28)]
    paths = sorted((ROOT / "slo/sli").glob("*.jsonl"))
    # The sli workflow adds a file a day after the seeded ones; those are real harvests.
    assert [p.stem for p in paths if p.stem <= seeded_days[-1]] == seeded_days
    for path in paths:
        data = path.read_bytes()
        points = parse_points(data)
        assert points and all(p.seeded == (path.stem in seeded_days) and str(p.day) == path.stem for p in points)
        assert points_to_bytes(points) == data


def test_missing_or_empty_sli_directory_has_no_points(tmp_path):
    assert load_sli_points(tmp_path / "absent") == ()
    assert load_sli_points(tmp_path) == ()
