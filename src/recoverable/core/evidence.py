"""Build Evidence Ledger records and parse them back. The only builder of records (AD-6)."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

# Private alias: a public name here would let other modules reach the record types
# without an import that the contracts in pyproject.toml can see.
from recoverable.core.model import record as _record
from recoverable.core.model.control_map import ControlMap

_RECORD_ADAPTER = TypeAdapter(_record.Record)


class _GraphSummary(BaseModel):
    """The parts of `graph.json` a Discovery Record needs; other fields are ignored."""

    model_config = ConfigDict(strict=True)

    schema_version: int = Field(ge=1, le=1)  # Literal[1] would accept `true`
    basis: Literal["state", "plan"]
    as_of: _record.UtcDatetime
    components: list[object]
    unmanaged_resources: list[object]


def build_discovery_record(
    graph_json: bytes,
    *,
    record_id: str,
    run_id: str,
    as_of: datetime,
    control_map: ControlMap,
) -> _record.DiscoveryRecord:
    """Build a stamped Discovery Record; raise ValueError naming any bad field."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of: must be timezone-aware")
    try:
        graph = _GraphSummary.model_validate_json(graph_json)
    except ValueError as error:
        raise ValueError(f"graph.json: {error}") from error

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


def parse_record(data: bytes) -> _record.Record:
    """Parse one ledger file's bytes; raise ValueError if they are not a record."""
    return _RECORD_ADAPTER.validate_json(data)


def _controls_for(kind: str, control_map: ControlMap) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                link.control
                for framework in control_map.frameworks
                for link in framework.links
                if link.record_kind == kind
            }
        )
    )
