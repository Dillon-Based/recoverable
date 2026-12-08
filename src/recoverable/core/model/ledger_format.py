"""How a record looks on disk (AD-6). Only `adapters.ledger_store` imports this module."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from recoverable.core.canonical import canonical_json_bytes

if TYPE_CHECKING:
    from recoverable.core.model.record import Record


def canonical_bytes(record: Record) -> bytes:
    """The record's file content, as canonical JSON."""
    return canonical_json_bytes(record.model_dump(mode="json"))


def relative_path(record: Record) -> PurePosixPath:
    """The record's path below the ledger root."""
    at = record.recorded_at
    name = f"{at:%Y%m%dT%H%M%SZ}-{record.kind}-{record.record_id}.jsonl"
    return PurePosixPath(f"{at:%Y}", name)
