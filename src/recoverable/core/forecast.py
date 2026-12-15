"""Whether a change has a Change Cost Forecast, and the Forecast (AD-3, AD-6, AD-11).

Pure: it reads the policy input `core.policy_input` built, the one `change-risk-tier` result, the Evidence Ledger
records, the cost model and the base Impact Tolerances, and never re-scores the tier or re-derives Blast Radius or
Dependency Status. Only `core.check` imports it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from recoverable.core.disruption import ABORT_CEILING_S, PROBE_INTERVAL_S, abort_deadline_s
from recoverable.core.model.forecast import (
    NO_CUSTOMER_IMPACT,
    BeyondTolerance,
    CostModel,
    Duration,
    DurationSource,
    Forecast,
    ScenarioDurations,
    SecondsRange,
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
UNPRICED = ("churn", "regulatory exposure", "partner impact", "opportunity", "human cost")


def forecast(
    policy_input: Mapping[str, Any],
    tier: TierResult,
    *,
    records: Iterable[Record],
    cost_model: CostModel | None,
    as_of: datetime,
    base_tolerances: Mapping[str, float],
) -> Forecast | None:
    """The Forecast of the planned change, or None when no planned change touches a Component.

    A change to only `_platform` or untagged resources, or no change at all, has no forecast. Without a cost model
    the Forecast holds the tier alone; with one, also the Failure Scenario durations of every
    `(business_service, component)` pair in `policy_input["dependency_statuses"]`, anchored on Experiment Records
    started at or before `as_of`, how far each runs past the Business Service's Impact Tolerance, and the unpriced
    flags when there is at least one pair.

    `base_tolerances` maps a Business Service to its Impact Tolerance in seconds in the base Catalog. It is the only
    source of Impact Tolerances here: a service it leaves out has no breach, whatever the policy input's Catalog says.
    """
    if not any(change["component"] is not None for change in policy_input["planned_changes"]):
        return None
    fields: dict[str, Any] = {
        "change_risk_tier_version": tier.version,
        "tier": tier.tier,
        "signals": tuple(Signal.model_validate(signal) for signal in tier.signals),
    }
    if cost_model is not None:
        durations = _durations(policy_input, tuple(records), cost_model, as_of, base_tolerances)
        fields |= {
            "durations": durations,
            "cost_model_version": cost_model.version,
            "cost_model_statement": cost_model.statement,
            "unpriced": UNPRICED if durations else (),
        }
    return Forecast.model_validate(fields)


def _durations(
    policy_input: Mapping[str, Any],
    records: tuple[Record, ...],
    cost_model: CostModel,
    as_of: datetime,
    tolerances: Mapping[str, float],
) -> tuple[ScenarioDurations, ...]:
    radius = {entry["component"]: tuple(entry["blast_radius"]) for entry in policy_input["changed_components"]}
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
        likely = _likely(cost_model)
        bad = _bad(cost_model, ceiling, None if anchor is None else anchor.record_id)
        tolerance = tolerances.get(service)
        entries.append(
            ScenarioDurations(
                business_service=service,
                component=component,
                contained=contained,
                likely=likely,
                bad=bad,
                impact_tolerance_s=tolerance,
                beyond_tolerance=None
                if tolerance is None
                else BeyondTolerance(
                    contained=_beyond(contained, tolerance),
                    likely=_beyond(likely, tolerance),
                    bad=_beyond(bad, tolerance),
                ),
            )
        )
    return tuple(entries)


def _beyond(duration: Duration, tolerance: float) -> SecondsRange:
    """The seconds by which each end of `duration` runs past `tolerance`."""
    return SecondsRange(low_s=max(0.0, duration.low_s - tolerance), high_s=max(0.0, duration.high_s - tolerance))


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
