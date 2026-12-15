"""The one input document Policies read (AD-3, AD-8): both graphs, the catalog and `as_of`, as canonical JSON.

It also owns the planned changes of a plan-based check and the changed Components with their Blast Radius and
Dependency Status, which the `change-risk-tier` Policy scores (AD-11).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.graph import concentration_risks, critical_blast_radius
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


CHANGE_RISK_TIER = "change-risk-tier"
TIER_CONTROL_PREFIX = "tier-control-"  # a Policy Finding whose `policy_id` starts with it is a tier control


@dataclass(frozen=True)
class TierResult:
    """The `change-risk-tier` Policy's one result: its version, the tier (`low|medium|high`) and its signals."""

    version: str
    tier: str
    signals: tuple[dict, ...]


@dataclass(frozen=True)
class PolicyResults:
    """What the Policies give for one policy input: the Policy Findings, and the Change Risk Tier results beside them."""

    findings: tuple[PolicyFinding, ...]
    tiers: tuple[TierResult, ...] = ()


class PolicyEvaluator(Protocol):
    """Evaluates every Policy against one policy input (the dict `build` returns) and gives their results.

    `adapters.conftest.ConftestEvaluator` runs the shipped Rego; tests pass an in-memory one.
    """

    def __call__(self, policy_input: dict, /) -> PolicyResults: ...


def _coverage(graph: Graph, records: Iterable[Record], as_of: datetime) -> dict[str, dict[str, int]]:
    """Per Business Service Coverage from `core.status`; Rego only compares these counts (AD-3)."""
    report = dependency_statuses(graph, records, as_of=as_of)
    services = sorted({d.business_service for d in report.dependencies})
    coverage = {s: report.coverage(s) for s in services}
    return {s: {"passing": c.passing, "total": c.total} for s, c in coverage.items()}


def _risks(graph: Graph) -> dict[str, list[str]]:
    """Each Concentration Risk from `core.graph` with the Business Services that critically depend on it."""
    services = critical_blast_radius(graph)
    return {component: list(services[component]) for component in concentration_risks(graph)}


PlannedValues = Mapping[str, Mapping[str, Any]]


def planned_changes(base: PlannedValues, head: PlannedValues, tier_data: Mapping[str, Any] | None) -> list[dict]:
    """The planned resource changes from base to head, compared by address, sorted by address; unchanged ones are left out.

    `base` and `head` map each address to its `type`, `component` and planned `values`. An address only in head is a
    `create`, only in base a `delete`. One in both whose values differ is a `replace` when a changed attribute is on
    the tier data's force-replace list for its type, else an `update`. `component` is head's, or base's for a delete.
    """
    force_replace = (tier_data or {}).get("force_replace") or {}
    changes = []
    for address in sorted(set(base) | set(head)):
        before, after = base.get(address), head.get(address)
        if before is not None and after is not None:
            old, new = before["values"], after["values"]
            changed = {key for key in set(old) | set(new) if old.get(key) != new.get(key)}
            if not changed:
                continue
            replaces = changed & set(force_replace.get(after["type"], ()))
            action, entry = ("replace" if replaces else "update"), after
        elif after is not None:
            action, entry = "create", after
        elif before is not None:
            action, entry = "delete", before
        else:
            continue
        changes.append({"address": address, "type": entry["type"], "component": entry["component"], "action": action})
    return changes


def _changed_components(changes: Iterable[dict], base: Graph, proposed: Graph) -> list[dict]:
    """Each Component a planned change touches, with its critical Blast Radius in the proposed graph (base when gone)."""
    proposed_ids = {c.id for c in proposed.components}
    proposed_radius, base_radius = critical_blast_radius(proposed), critical_blast_radius(base)
    components = sorted({c["component"] for c in changes if c["component"] is not None})
    return [
        {
            "component": component,
            "blast_radius": list((proposed_radius if component in proposed_ids else base_radius).get(component, ())),
        }
        for component in components
    ]


def _dependency_statuses(
    changed: Iterable[dict], base: Graph, proposed: Graph, records: tuple, as_of: datetime
) -> list[dict]:
    """The Dependency Status of exactly each (Business Service, changed Component) pair of `changed`."""
    proposed_ids = {c.id for c in proposed.components}
    reports = {
        "proposed": dependency_statuses(proposed, records, as_of=as_of),
        "base": dependency_statuses(base, records, as_of=as_of),
    }
    statuses = []
    for entry in changed:
        component = entry["component"]
        report = reports["proposed" if component in proposed_ids else "base"]
        by_pair = {(d.business_service, d.component): d.status for d in report.dependencies}
        statuses.extend(
            {"business_service": service, "component": component, "status": str(by_pair[(service, component)])}
            for service in entry["blast_radius"]
        )
    return sorted(statuses, key=lambda s: (s["business_service"], s["component"]))


def build(
    base: Graph,
    proposed: Graph,
    catalog: Catalog,
    as_of: datetime,
    records: Iterable[Record] = (),
    planned_resources: Iterable[dict] = (),
    *,
    base_planned: PlannedValues | None = None,
    head_planned: PlannedValues | None = None,
    tier_data: Mapping[str, Any] | None = None,
    labels: Iterable[str] = (),
) -> dict:
    """The policy input; the same arguments give the same document.

    `coverage.proposed` maps each Business Service with a Critical Dependency in the proposed graph to its
    passing and total counts, from the same ledger `records` and `as_of` as the rest of the check. `planned_resources` are the proposed plan's
    taggable resources (address, type, `tags_all`); a check from graphs has none.
    `base_planned` and `head_planned` are the two plans' planned values by address (see `planned_changes`); a check
    from graphs has none. `tier_data` is the `change-risk-tier` Policy's data, or None when the base has none.
    `labels` are the pull request's label names, which the tier-control Policies compare with the controls the tier
    expects; `labels` is always present, sorted and without repeats.
    """
    records = tuple(records)
    changes = planned_changes(base_planned or {}, head_planned or {}, tier_data)
    changed = _changed_components(changes, base, proposed)
    return {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base": base.model_dump(mode="json", by_alias=True),
        "proposed": proposed.model_dump(mode="json", by_alias=True),
        "catalog": catalog.policy_view(),
        "coverage": {"proposed": _coverage(proposed, records, as_of)},
        "planned_resources": list(planned_resources),
        "concentration_risks": {"base": _risks(base), "proposed": _risks(proposed)},
        "planned_changes": changes,
        "changed_components": changed,
        "dependency_statuses": _dependency_statuses(changed, base, proposed, records, as_of),
        "change_risk_tier": None if tier_data is None else dict(tier_data),
        "labels": sorted(set(labels)),
    }


def to_bytes(policy_input: dict) -> bytes:
    """Canonical JSON bytes of the input (AD-5)."""
    return canonical_json_bytes(policy_input)
