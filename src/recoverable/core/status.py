"""Dependency Status and Coverage from the Evidence Ledger (AD-3).

The only owner of both; the Runbooks, the report, the Resilience Check and Policies call it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

from recoverable.core.model.graph import Graph

if TYPE_CHECKING:
    # Type-only: record types are built and imported at runtime by `core.evidence` alone (AD-6).
    from recoverable.core.model.record import Record

_STALE_AFTER = timedelta(days=90)


class DependencyStatus(StrEnum):
    """A Critical Dependency's testing state."""

    UNTESTED = "Untested"
    PASSING = "Passing"
    FAILING = "Failing"
    STALE = "Stale"


@dataclass(frozen=True)
class LatestResult:
    """The latest Result recorded for one Business Service and Component."""

    record_id: str
    recorded_at: datetime
    disruption_duration_s: float
    aborted: bool
    passed: bool


@dataclass(frozen=True)
class DependencyState:
    """One Critical Dependency's Dependency Status and the Result it comes from."""

    business_service: str
    component: str
    status: DependencyStatus
    latest: LatestResult | None


@dataclass(frozen=True)
class Coverage:
    """Critical Dependencies that are Passing, out of all of them."""

    passing: int
    total: int

    def __str__(self) -> str:
        return f"{self.passing}/{self.total}"


@dataclass(frozen=True)
class StatusReport:
    """Every Critical Dependency's state, sorted by Business Service then Component."""

    dependencies: tuple[DependencyState, ...]

    @property
    def overall(self) -> Coverage:
        return _coverage(self.dependencies)

    def for_service(self, business_service: str) -> tuple[DependencyState, ...]:
        return tuple(d for d in self.dependencies if d.business_service == business_service)

    def coverage(self, business_service: str) -> Coverage:
        return _coverage(self.for_service(business_service))


def dependency_statuses(graph: Graph, records: Iterable[Record], *, as_of: datetime) -> StatusReport:
    """Status of each Critical Dependency in `graph` from the latest Result recorded at or before `as_of`.

    Stale when that record is more than 90 days old, even if it failed. An aborted Result is Failing.
    """
    if as_of.utcoffset() is None:
        raise ValueError("as_of: must be timezone-aware")
    # Later records are left out, so the answer for one `as_of` survives ledger growth.
    latest: dict[tuple[str, str], LatestResult] = {}
    for record in records:
        if record.kind != "experiment" or record.recorded_at > as_of:
            continue
        for result in record.body.results:
            key = (result.business_service, result.component)
            known = latest.get(key)
            if known is None or (record.recorded_at, record.record_id) > (known.recorded_at, known.record_id):
                latest[key] = LatestResult(
                    record_id=record.record_id,
                    recorded_at=record.recorded_at,
                    disruption_duration_s=result.disruption_duration_s,
                    aborted=result.aborted,
                    passed=result.passed,
                )
    states = [
        _state(d.business_service, d.component, latest.get((d.business_service, d.component)), as_of)
        for d in graph.dependencies
        if d.critical
    ]
    return StatusReport(tuple(sorted(states, key=lambda s: (s.business_service, s.component))))


def _state(service: str, component: str, latest: LatestResult | None, as_of: datetime) -> DependencyState:
    if latest is None:
        status = DependencyStatus.UNTESTED
    elif as_of - latest.recorded_at > _STALE_AFTER:
        status = DependencyStatus.STALE
    elif latest.passed:
        status = DependencyStatus.PASSING
    else:
        status = DependencyStatus.FAILING
    return DependencyState(service, component, status, latest)


def _coverage(states: Iterable[DependencyState]) -> Coverage:
    rows = list(states)
    return Coverage(sum(s.status is DependencyStatus.PASSING for s in rows), len(rows))
