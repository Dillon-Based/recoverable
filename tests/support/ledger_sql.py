"""What the `tests/sql` modules share: fixture paths, ledger helpers, and each saved query's name, header and
expected rows. The rows are worked out by the query's Python owner, not by SQL (AD-3)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records
from recoverable.core.evidence import ControlStatus, control_statuses
from recoverable.core.model.graph import Graph
from recoverable.core.status import dependency_statuses
from tests.builders import FIXTURE_LEDGER_CASES

FIXTURES = "tests/fixtures/ledgers"
# The folder name of the root holding every fixture ledger, and the test id for it.
MERGED = "merged"
# Its Critical Dependencies cover every fixture Result.
GRAPH = "tests/fixtures/discovery/graph.json"

LATEST_EXPERIMENT = "latest-experiment-per-component"
LATEST_EXPERIMENT_HEADER = ["target_component", "record_id", "recorded_at", "fault_type", "aborted"]

RESULTS_AGAINST_TOLERANCE = "results-against-tolerance"
RESULTS_AGAINST_TOLERANCE_HEADER = [
    "business_service",
    "component",
    "record_id",
    "recorded_at",
    "disruption_duration_s",
    "disruption_bound",
    "impact_tolerance_s",
    "passed",
    "aborted",
]

CONTROLS_NOT_EVIDENCED = "controls-not-evidenced"
CONTROLS_NOT_EVIDENCED_HEADER = ["control", "status", "latest_recorded_at"]

COVERAGE = "coverage"
COVERAGE_HEADER = ["business_service", "passing", "total"]


def table(stdout: str) -> list[list[str]]:
    """The cells of a printed table."""
    # Two spaces or more: `No Evidence` holds one. An empty last cell is left out.
    return [re.split(r" {2,}", line) for line in stdout.splitlines()]


def utc(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def hashes(ledger: Path) -> dict[str, str]:
    """The sha256 of every file under `ledger`."""
    return {
        path.relative_to(ledger).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in ledger.rglob("*")
        if path.is_file()
    }


def write_record(repo_root: Path, ledger: Path, name: str, **changes: object) -> None:
    """Write a copy of a fixture Experiment Record with `changes` to its envelope or body."""
    source = next((repo_root / FIXTURES / "one-failed-result").rglob("*-experiment-*.jsonl"))
    record = json.loads(source.read_text(encoding="utf-8"))
    for key, value in changes.items():
        (record if key in record else record["body"])[key] = value
    ledger.mkdir(parents=True, exist_ok=True)
    (ledger / f"{name}.jsonl").write_text(json.dumps(record, indent=2), encoding="utf-8")


def merge_fixture_ledgers(repo_root: Path, root: Path) -> Path:
    """Copy every fixture ledger into `root`."""
    for case in FIXTURE_LEDGER_CASES:
        shutil.copytree(repo_root / FIXTURES / case, root, dirs_exist_ok=True)
    return root


def expected_latest_experiments(ledger: Path, as_of: datetime) -> list[list[str]]:
    """The rows of `latest-experiment-per-component`, worked out from the ledger's owners."""
    latest = {}
    for record in load_records(ledger):
        if record.kind != "experiment" or record.recorded_at > as_of:
            continue
        known = latest.get(record.body.target_component)
        if known is None or (record.recorded_at, record.record_id) > (known.recorded_at, known.record_id):
            latest[record.body.target_component] = record
    return [
        [
            component,
            record.record_id,
            utc(record.recorded_at),
            record.body.fault_type,
            "true" if record.body.aborted else "false",
        ]
        for component, record in sorted(latest.items())
    ]


def expected_results_against_tolerance(graph: Graph, ledger: Path, as_of: datetime) -> list[list[str]]:
    """The rows of `results-against-tolerance`, worked out by `core.status`."""
    records = load_records(ledger)
    by_id = {record.record_id: record for record in records}
    rows = []
    for state in dependency_statuses(graph, records, as_of=as_of).dependencies:
        latest = state.latest
        if latest is None:
            continue
        # `LatestResult` has no Impact Tolerance: it is in the record the Result came from.
        [tolerance] = [
            r.impact_tolerance_s
            for r in by_id[latest.record_id].body.results
            if (r.business_service, r.component) == (state.business_service, state.component)
        ]
        rows.append(
            [
                state.business_service,
                state.component,
                latest.record_id,
                utc(latest.recorded_at),
                str(latest.disruption_duration_s),
                "at-least" if latest.aborted else "measured",
                str(tolerance),
                "true" if latest.passed else "false",
                "true" if latest.aborted else "false",
            ]
        )
    return rows


def expected_controls_not_evidenced(controls: Path, ledger: Path, as_of: datetime) -> list[list[str]]:
    """The rows of `controls-not-evidenced`, worked out by `control_statuses`."""
    rows = control_statuses(load_records(ledger), control_map=load_control_map(controls), as_of=as_of)
    return [
        [row.control, row.status.value, *([utc(row.latest_recorded_at)] if row.latest_recorded_at else [])]
        for row in rows
        if row.status != ControlStatus.EVIDENCED
    ]


def expected_coverage(graph: Path, ledger: Path, as_of: datetime) -> list[list[str]]:
    """The rows of `coverage`, worked out by `core.status`."""
    report = dependency_statuses(
        Graph.model_validate_json(graph.read_bytes()), load_records(ledger), as_of=as_of
    )
    coverages = [
        (service, report.coverage(service))
        for service in sorted({state.business_service for state in report.dependencies})
    ]
    coverages.append(("(overall)", report.overall))
    return [[name, str(coverage.passing), str(coverage.total)] for name, coverage in coverages]
