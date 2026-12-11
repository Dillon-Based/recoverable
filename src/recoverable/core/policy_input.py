"""The one input document Policies read (AD-3, AD-8): both graphs, the catalog and `as_of`, as canonical JSON."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.model.graph import Graph


@dataclass(frozen=True)
class PolicyFinding:
    """One Policy result; Python, not the rules engine, decides what `severity` means."""

    policy_id: str
    version: str
    severity: str
    message: str


def build(base: Graph, proposed: Graph, catalog: dict, as_of: datetime) -> dict:
    """The policy input; the same arguments give the same document."""
    return {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base": base.model_dump(mode="json", by_alias=True),
        "proposed": proposed.model_dump(mode="json", by_alias=True),
        "catalog": catalog,
    }


def to_bytes(policy_input: dict) -> bytes:
    """Canonical JSON bytes of the input (AD-5)."""
    return canonical_json_bytes(policy_input)
