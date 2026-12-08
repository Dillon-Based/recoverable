"""How a record looks on disk (AD-6). Only `adapters.ledger_store` imports this module."""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from recoverable.core.model.record import DiscoveryRecord


def canonical_bytes(record: DiscoveryRecord) -> bytes:
    """Canonical JSON (AD-5): sorted keys, 2-space indent, trailing newline."""
    text = json.dumps(record.model_dump(mode="json"), sort_keys=True, indent=2)
    return f"{text}\n".encode()


def relative_path(record: DiscoveryRecord) -> PurePosixPath:
    """The record's path below the ledger root."""
    at = record.recorded_at
    name = f"{at:%Y%m%dT%H%M%SZ}-{record.kind}-{record.record_id}.jsonl"
    return PurePosixPath(f"{at:%Y}", name)
