"""The one input document Policies read (AD-3, AD-8): both graphs, the catalog and `as_of`, as canonical JSON."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.graph import concentration_risks
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph
from recoverable.core.status import dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.record import Record


@dataclass(frozen=True)
class PolicyFinding:
    """One Policy result; Python, not the rules engine, decides what `severity` means."""

    policy_id: str
    version: str
    severity: str
    message: str


class PolicyEvaluator(Protocol):
    """Evaluates every Policy against one policy input (the dict `build` returns) and gives their Policy Findings.

    `adapters.conftest.ConftestEvaluator` runs the shipped Rego; tests pass an in-memory one.
    """

    def __call__(self, policy_input: dict, /) -> tuple[PolicyFinding, ...]: ...


def _coverage(graph: Graph, records: Iterable[Record], as_of: datetime) -> dict[str, dict[str, int]]:
    """Per Business Service Coverage from `core.status`; Rego only compares these counts (AD-3)."""
    report = dependency_statuses(graph, records, as_of=as_of)
    services = sorted({d.business_service for d in report.dependencies})
    coverage = {s: report.coverage(s) for s in services}
    return {s: {"passing": c.passing, "total": c.total} for s, c in coverage.items()}


def _risks(graph: Graph) -> dict[str, list[str]]:
    """Each Concentration Risk from `core.graph` with the Business Services that critically depend on it."""
    return {
        component: sorted({d.business_service for d in graph.dependencies if d.critical and d.component == component})
        for component in concentration_risks(graph)
    }


def build(
    base: Graph,
    proposed: Graph,
    catalog: Catalog,
    as_of: datetime,
    records: Iterable[Record] = (),
    planned_resources: Iterable[dict] = (),
) -> dict:
    """The policy input; the same arguments give the same document.

    `coverage.proposed` maps each Business Service with a Critical Dependency in the proposed graph to its
    passing and total counts, from the same ledger `records` and `as_of` as the rest of the check. `planned_resources` are the proposed plan's
    taggable resources (address, type, `tags_all`); a check from graphs has none.
    """
    records = tuple(records)
    return {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base": base.model_dump(mode="json", by_alias=True),
        "proposed": proposed.model_dump(mode="json", by_alias=True),
        "catalog": catalog.policy_view(),
        "coverage": {"proposed": _coverage(proposed, records, as_of)},
        "planned_resources": list(planned_resources),
        "concentration_risks": {"base": _risks(base), "proposed": _risks(proposed)},
    }


def to_bytes(policy_input: dict) -> bytes:
    """Canonical JSON bytes of the input (AD-5)."""
    return canonical_json_bytes(policy_input)
