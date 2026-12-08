"""The create-only ledger on disk (AD-6): P0 ledger integrity."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records, mint_ulid, write_record
from recoverable.core.evidence import build_discovery_record
from recoverable.core.model.record import DiscoveryRecord, ExperimentRecord

pytestmark = pytest.mark.p0

EXPERIMENT_FILE = "2026/20261207T120000Z-experiment-01KBWJ3Q8ZJ7M4N2P6R9T5V0XA.jsonl"


@pytest.fixture
def experiment_ledger(repo_root: Path) -> Path:
    """The checked-in ledger holding the fixture Experiment Record; read only."""
    return repo_root / "tests/fixtures/experiment"


@pytest.fixture
def ledger_root(tmp_path: Path) -> Path:
    return tmp_path / "evidence" / "ledger"


@pytest.fixture
def build(repo_root, as_of, new_id):
    graph_json = (repo_root / "tests/fixtures/graph/graph.json").read_bytes()
    control_map = load_control_map(repo_root / "controls")

    def _build(**overrides):
        arguments = {
            "record_id": new_id(),
            "run_id": new_id(),
            "as_of": as_of,
            "control_map": control_map,
        }
        return build_discovery_record(graph_json, **(arguments | overrides))

    return _build


def test_record_lands_as_one_canonical_file_and_loads_back(
    build, ledger_root, tmp_path, repo_root
):
    record = build()

    path = write_record(ledger_root, record)

    name = f"20261207T120000Z-discovery-{record.record_id}.jsonl"
    assert path == ledger_root / "2026" / name
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [path]
    graph_json = (repo_root / "tests/fixtures/graph/graph.json").read_bytes()
    expected = {
        "schema_version": 1,
        "record_id": record.record_id,
        "kind": "discovery",
        "recorded_at": "2026-12-07T12:00:00Z",
        "run_id": record.run_id,
        "controls": [
            "nist-csf-2.0:ID.AM",
            "pra-fca:PRA-OR-2.1",
            "pra-fca:PRA-OR-4.1",
            "pra-fca:SYSC-15A.2.1",
            "pra-fca:SYSC-15A.4.1",
        ],
        "control_map_version": load_control_map(repo_root / "controls").version,
        "body": {
            "basis": "state",
            "as_of": "2026-12-07T11:30:00Z",
            "graph_sha256": hashlib.sha256(graph_json).hexdigest(),
            "component_count": 6,
            "unmanaged_resource_count": 1,
        },
    }
    assert path.read_bytes() == (json.dumps(expected, sort_keys=True, indent=2) + "\n").encode()
    assert load_records(ledger_root) == [record]


def test_second_write_is_refused_and_leaves_the_bytes_unchanged(build, ledger_root, new_id):
    record_id = new_id()
    path = write_record(ledger_root, build(record_id=record_id))
    original = path.read_bytes()

    # Same path, different content: only the run_id differs.
    with pytest.raises(FileExistsError):
        write_record(ledger_root, build(record_id=record_id))

    assert path.read_bytes() == original


def test_records_load_in_relative_path_order(build, ledger_root, as_of):
    later = build(as_of=as_of.replace(year=2027))
    earlier = build()
    write_record(ledger_root, later)
    write_record(ledger_root, earlier)

    assert load_records(ledger_root) == [earlier, later]


def test_missing_ledger_loads_as_empty(ledger_root):
    assert load_records(ledger_root) == []


@pytest.mark.parametrize("data", [b"not json\n", b"{}\n", b"", b"\xff"])
def test_corrupt_ledger_file_fails_the_load_by_name(build, ledger_root, data):
    write_record(ledger_root, build())
    corrupt = ledger_root / "2026" / "corrupt.jsonl"
    corrupt.write_bytes(data)

    with pytest.raises(ValueError, match="corrupt.jsonl"):
        load_records(ledger_root)


def test_minted_ids_are_ulids_the_record_accepts(build):
    record_id, run_id = mint_ulid(), mint_ulid()

    record = build(record_id=record_id, run_id=run_id)

    assert record_id != run_id
    assert (record.record_id, record.run_id) == (record_id, run_id)


def test_experiment_record_round_trips_to_the_same_path_and_bytes(experiment_ledger, ledger_root):
    [record] = load_records(experiment_ledger)

    path = write_record(ledger_root, record)

    assert path.relative_to(ledger_root).as_posix() == EXPERIMENT_FILE
    assert path.read_bytes() == (experiment_ledger / EXPERIMENT_FILE).read_bytes()


def test_both_record_kinds_load_as_their_own_type_in_path_order(
    build, experiment_ledger, ledger_root, as_of
):
    [experiment] = load_records(experiment_ledger)
    later = build(as_of=as_of.replace(year=2027))
    earlier = build(as_of=as_of.replace(year=2025))
    for record in (later, experiment, earlier):
        write_record(ledger_root, record)

    records = load_records(ledger_root)

    assert records == [earlier, experiment, later]
    assert [type(record) for record in records] == [
        DiscoveryRecord,
        ExperimentRecord,
        DiscoveryRecord,
    ]


def _pass_an_aborted_result(body: dict) -> None:
    body["results"][0] |= {"aborted": True, "passed": True}


def _drop_a_timeline(body: dict) -> None:
    del body["probe_timelines"]["view-balance"]


@pytest.mark.parametrize(
    ("break_body", "named"),
    [
        (_pass_an_aborted_result, r"body\.results\.0\.passed"),
        (_drop_a_timeline, r"body\.probe_timelines\n.*view-balance"),
    ],
)
def test_invalid_experiment_record_fails_the_load_by_file_and_field(
    experiment_ledger, ledger_root, break_body, named
):
    document = json.loads((experiment_ledger / EXPERIMENT_FILE).read_bytes())
    break_body(document["body"])
    path = ledger_root / EXPERIMENT_FILE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document))

    with pytest.raises(ValueError, match=named) as refused:
        load_records(ledger_root)

    assert str(path) in str(refused.value)
