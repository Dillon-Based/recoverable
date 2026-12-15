"""Build Evidence Ledger records, parse them back and compute Control Status.

The only builder of records (AD-6) and the only owner of Control Status (AD-3).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter
from pydantic.json_schema import GenerateJsonSchema

# Private alias: a public name here would let other modules reach the record types
# without an import that the contracts in pyproject.toml can see.
from recoverable.core.model import record as _record
from recoverable.core.model.control_map import ControlMap
from recoverable.core.model.forecast import Forecast

_RECORD_ADAPTER = TypeAdapter(_record.Record)
_EVIDENCE_WINDOW = timedelta(days=90)


class ControlStatus(StrEnum):
    """Whether a Control has current evidence."""

    EVIDENCED = "Evidenced"
    LAPSED = "Lapsed"
    NO_EVIDENCE = "No Evidence"


@dataclass(frozen=True)
class ControlEvidence:
    """One Control's Control Status and the records that evidence it."""

    control: str
    status: ControlStatus
    record_ids: tuple[str, ...]
    latest_recorded_at: datetime | None


class _Graph(BaseModel):
    """What every read of `graph.json` checks."""

    model_config = ConfigDict(strict=True)

    schema_version: _record.VersionOne


class _GraphSummary(_Graph):
    """The parts of `graph.json` a Discovery Record needs; other fields are ignored."""

    basis: Literal["state", "plan"]
    as_of: _record.UtcDatetime
    components: list[object]
    unmanaged_resources: list[object]


class _GraphComponent(BaseModel):
    model_config = ConfigDict(strict=True)

    id: str
    third_party: bool


class _GraphComponents(_Graph):
    """The parts of `graph.json` an Experiment Record needs; other fields are ignored."""

    components: list[_GraphComponent]


def build_discovery_record(
    graph_json: bytes,
    *,
    record_id: str,
    run_id: str,
    as_of: datetime,
    control_map: ControlMap,
) -> _record.DiscoveryRecord:
    """Build a stamped Discovery Record; raise ValueError naming any bad field."""
    _require_aware(as_of)
    graph = _parse_graph(_GraphSummary, graph_json)

    return _record.DiscoveryRecord(
        schema_version=1,
        record_id=record_id,
        kind="discovery",
        recorded_at=as_of,
        run_id=run_id,
        controls=_controls_for("discovery", control_map),
        control_map_version=control_map.version,
        body=_record.DiscoveryBody(
            basis=graph.basis,
            as_of=graph.as_of,
            graph_sha256=hashlib.sha256(graph_json).hexdigest(),
            component_count=len(graph.components),
            unmanaged_resource_count=len(graph.unmanaged_resources),
        ),
    )


def build_experiment_record(
    graph_json: bytes,
    *,
    target_component: str,
    fault_type: str,
    mechanism: str,
    started_at: datetime,
    ended_at: datetime,
    aborted: bool,
    results: Sequence[Mapping[str, object]],
    probe_timelines: Mapping[str, Sequence[Mapping[str, object]]],
    record_id: str,
    run_id: str,
    as_of: datetime,
    control_map: ControlMap,
) -> _record.ExperimentRecord:
    """Build a stamped Experiment Record; raise ValueError naming any bad field."""
    _require_aware(as_of)
    graph = _parse_graph(_GraphComponents, graph_json)
    # Read from the graph, not the caller, so third-party Controls cannot be left off.
    targets = [c.third_party for c in graph.components if c.id == target_component]
    if not targets:
        raise ValueError(f"target_component: {target_component!r} is not in graph.json")

    body = _record.ExperimentBody.model_validate(
        {
            "target_component": target_component,
            "fault_type": fault_type,
            "mechanism": mechanism,
            "started_at": started_at,
            "ended_at": ended_at,
            "aborted": aborted,
            "results": _plain(results),
            "probe_timelines": _plain(probe_timelines),
        }
    )
    # Sorted after validation, so a bad Result is reported rather than breaking the sort.
    ordered = tuple(sorted(body.results, key=lambda r: (r.business_service, r.component)))

    return _record.ExperimentRecord(
        schema_version=1,
        record_id=record_id,
        kind="experiment",
        recorded_at=as_of,
        run_id=run_id,
        controls=_controls_for("experiment", control_map, third_party_target=any(targets)),
        control_map_version=control_map.version,
        body=body.model_copy(update={"results": ordered}),
    )


def build_forecast_record(
    *,
    pr: int,
    base_commit: str,
    merge_commit: str,
    checked_head: str | None,
    as_of: datetime,
    labels: Sequence[str],
    input_versions: Mapping[str, str],
    forecast: Forecast,
    record_id: str,
    run_id: str,
    recorded_at: datetime,
    control_map: ControlMap,
) -> _record.ForecastRecord:
    """Stamp the forecast as of the merge committer time, independently of when it was recorded.

    checked_head is the last completed Resilience Check head, if any. Each input path
    names one file and maps to its Git blob id at base_commit.
    """
    _require_aware(as_of)
    if isinstance(labels, str):
        raise ValueError("labels: expected a sequence of labels, got a string")
    return _record.ForecastRecord(
        schema_version=1,
        record_id=record_id,
        kind="forecast",
        recorded_at=recorded_at,
        run_id=run_id,
        controls=_controls_for("forecast", control_map),
        control_map_version=control_map.version,
        body=_record.ForecastBody(
            pr=pr,
            base_commit=base_commit,
            merge_commit=merge_commit,
            checked_head=checked_head,
            as_of=as_of,
            labels=tuple(labels),
            input_versions=dict(input_versions),
            forecast=forecast,
        ),
    )


def parse_record(data: bytes) -> _record.Record:
    """Parse one ledger file's bytes; raise ValueError if they are not a record."""
    return _RECORD_ADAPTER.validate_json(data)


def record_schema() -> dict[str, object]:
    """The JSON Schema of one ledger file; model rules it cannot express stay in `parse_record`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **_RECORD_ADAPTER.json_schema()}


def control_statuses(
    records: Iterable[_record.Record], *, control_map: ControlMap, as_of: datetime
) -> tuple[ControlEvidence, ...]:
    """One row per allowlisted Control, sorted by id, from the records' stamped `controls`."""
    _require_aware(as_of)
    # Later records are left out, so the answer for one `as_of` survives ledger growth.
    counting = [record for record in records if record.recorded_at <= as_of]
    # The allowlists, not the links: an unlinked Control keeps its stamped evidence.
    controls = {control for framework in control_map.frameworks for control in framework.allowlist}

    rows = []
    for control in sorted(controls):
        evidencing = [record for record in counting if control in record.controls]
        latest = max((record.recorded_at for record in evidencing), default=None)
        if latest is None:
            status = ControlStatus.NO_EVIDENCE
        elif as_of - latest <= _EVIDENCE_WINDOW:
            status = ControlStatus.EVIDENCED
        else:
            status = ControlStatus.LAPSED
        record_ids = tuple(sorted(record.record_id for record in evidencing))
        rows.append(ControlEvidence(control, status, record_ids, latest))
    return tuple(rows)


def _parse_graph[G: _Graph](model: type[G], graph_json: bytes) -> G:
    try:
        return model.model_validate_json(graph_json)
    except ValueError as error:
        raise ValueError(f"graph.json: {error}") from error


def _require_aware(as_of: datetime) -> None:
    if as_of.utcoffset() is None:
        raise ValueError("as_of: must be timezone-aware")


def _plain(value: object) -> object:
    """Strict models take dicts and tuples, not other mappings or sequences."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return tuple(_plain(item) for item in value)
    return value


def _controls_for(kind: str, control_map: ControlMap, *, third_party_target: bool | None = None) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                link.control
                for framework in control_map.frameworks
                for link in framework.links
                if link.record_kind == kind
                and (link.when is None or link.when.third_party_target == third_party_target)
            }
        )
    )
