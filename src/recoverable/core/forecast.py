"""Whether a change has a Change Cost Forecast, and the Forecast (AD-3, AD-6, AD-11).

Pure: it reads the policy input `core.policy_input` built, the one `change-risk-tier` result, the Evidence Ledger
records and the cost model, and never re-scores the tier or re-derives Dependency Status. Only `core.check` imports it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from recoverable.core.disruption import ABORT_CEILING_S, PROBE_INTERVAL_S, abort_deadline_s
from recoverable.core.model.forecast import (
    NO_CUSTOMER_IMPACT,
    CostModel,
    Duration,
    DurationSource,
    Forecast,
    ScenarioDurations,
    Signal,
)
from recoverable.core.policy_input import TierResult

if TYPE_CHECKING:
    from recoverable.core.model.record import ExperimentRecord, Record

UNTESTED = "Untested"  # `core.status.DependencyStatus.UNTESTED`, as the policy input carries it
ALERTING_DELAY = "alerting_delay_s"
MANUAL_ROLLBACK = "manual_rollback_s"
FIX_FORWARD = "fix_forward_multiplier"
UNMEASURED_DEFAULT = "unmeasured_default_s"


def forecast(
    policy_input: Mapping[str, Any],
    tier: TierResult,
    *,
    records: Iterable[Record],
    cost_model: CostModel | None,
    as_of: datetime,
) -> Forecast | None:
    """The Forecast of the planned change, or None when no planned change touches a Component.

    A change to only `_platform` or untagged resources, or no change at all, has no forecast. Without a cost model
    the Forecast holds the tier alone; with one, also the Failure Scenario durations of every
    `(business_service, component)` pair in `policy_input["dependency_statuses"]`, anchored on Experiment Records
    started at or before `as_of`.
    """
    if not any(change["component"] is not None for change in policy_input["planned_changes"]):
        return None
    fields: dict[str, Any] = {
        "change_risk_tier_version": tier.version,
        "tier": tier.tier,
        "signals": tuple(Signal.model_validate(signal) for signal in tier.signals),
    }
    if cost_model is not None:
        fields |= {
            "durations": _durations(policy_input, tuple(records), cost_model, as_of),
            "cost_model_version": cost_model.version,
            "cost_model_statement": cost_model.statement,
        }
    return Forecast.model_validate(fields)


def _durations(
    policy_input: Mapping[str, Any], records: tuple[Record, ...], cost_model: CostModel, as_of: datetime
) -> tuple[ScenarioDurations, ...]:
    radius = {entry["component"]: tuple(entry["blast_radius"]) for entry in policy_input["changed_components"]}
    tolerances = _catalog_tolerances(policy_input["catalog"])
    pairs = sorted(
        (status["business_service"], status["component"], status["status"])
        for status in policy_input["dependency_statuses"]
    )
    entries = []
    for service, component, status in pairs:
        anchor = _anchor(records, component, as_of)
        if anchor is None:
            ceiling = _ceiling(tolerances.get(s) for s in radius.get(component, ()))
        else:
            ceiling = _ceiling(result.impact_tolerance_s for result in anchor.body.results)
        contained = _unmeasured(cost_model) if status == UNTESTED or anchor is None else _measured(anchor, ceiling)
        entries.append(
            ScenarioDurations(
                business_service=service,
                component=component,
                contained=contained,
                likely=_likely(cost_model),
                bad=_bad(cost_model, ceiling, None if anchor is None else anchor.record_id),
            )
        )
    return tuple(entries)


def _catalog_tolerances(catalog: Mapping[str, Any]) -> dict[str, float]:
    """Each Business Service's Impact Tolerance in seconds; one the Catalog gives none is left out."""
    return {
        service: float(fields["impact_tolerance"]["seconds"])
        for service, fields in catalog["services"].items()
        if fields.get("impact_tolerance") is not None
    }


def _ceiling(tolerances: Iterable[float | None]) -> float:
    """The abort ceiling over `tolerances`; ABORT_CEILING_S when there are none."""
    known = [tolerance for tolerance in tolerances if tolerance is not None]
    return abort_deadline_s(known) if known else ABORT_CEILING_S


def _anchor(records: Iterable[Record], component: str, as_of: datetime) -> ExperimentRecord | None:
    """The latest Experiment Record targeting `component` by `started_at` at or before `as_of`; ties by `record_id`."""
    candidates = [
        record
        for record in records
        if record.kind == "experiment" and record.body.target_component == component and record.body.started_at <= as_of
    ]
    return max(candidates, key=lambda r: (r.body.started_at, r.record_id), default=None)


def _measured(anchor: ExperimentRecord, ceiling: float) -> Duration:
    """The worst Disruption Duration across the anchor's Results; an aborted anchor's high end is the abort ceiling."""
    worst = max((result.disruption_duration_s for result in anchor.body.results), default=0.0)
    if anchor.body.aborted:
        source = DurationSource(label="lower bound (aborted)", record_id=anchor.record_id, keys=())
        return Duration(low_s=worst, high_s=max(worst, ceiling), source=source)
    note = NO_CUSTOMER_IMPACT if worst == 0 else None
    source = DurationSource(label="measured", record_id=anchor.record_id, keys=(), note=note)
    return Duration(low_s=worst, high_s=worst, source=source)


def _unmeasured(cost_model: CostModel) -> Duration:
    default = cost_model.durations.unmeasured_default_s
    source = DurationSource(label="unmeasured", record_id=None, keys=(UNMEASURED_DEFAULT,))
    return Duration(low_s=default.low, high_s=default.high, source=source)


def _likely(cost_model: CostModel) -> Duration:
    """Time to detect (one Probe interval plus the alerting delay) plus a manual rollback."""
    alerting, rollback = cost_model.durations.alerting_delay_s, cost_model.durations.manual_rollback_s
    source = DurationSource(label="assumed", record_id=None, keys=tuple(sorted((ALERTING_DELAY, MANUAL_ROLLBACK))))
    return Duration(
        low_s=PROBE_INTERVAL_S + alerting.low + rollback.low,
        high_s=PROBE_INTERVAL_S + alerting.high + rollback.high,
        source=source,
    )


def _bad(cost_model: CostModel, ceiling: float, record_id: str | None) -> Duration:
    """The abort ceiling times the fix-forward multiplier; `record_id` names the anchor the ceiling came from."""
    multiplier = cost_model.durations.fix_forward_multiplier
    source = DurationSource(label="assumed", record_id=record_id, keys=(FIX_FORWARD,))
    return Duration(low_s=ceiling * multiplier.low, high_s=ceiling * multiplier.high, source=source)
