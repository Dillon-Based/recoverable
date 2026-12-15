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
    SCENARIOS,
    AppliedWeights,
    BeyondTolerance,
    CostAtRisk,
    CostDifference,
    CostModel,
    CreditStep,
    Duration,
    DurationSource,
    FallbackComparison,
    Forecast,
    Money,
    Pricing,
    ProbabilityBand,
    ScenarioDurations,
    SecondsRange,
    ServiceBreach,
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
IRREVERSIBLE = "irreversible-change"  # the `change-risk-tier` signal id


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
    flags when there is at least one pair. With `pricing` in the cost model and at least one pair, also the Cost at
    Risk.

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
        if cost_model.pricing is not None and durations:
            irreversible = any(signal.id == IRREVERSIBLE for signal in fields["signals"])
            fields["cost"] = _cost_at_risk(durations, cost_model.pricing, tier.tier, irreversible)
    return Forecast.model_validate(fields)


def compare_fallback(
    without: Forecast, with_fallback: Forecast, *, as_of: datetime, what_if_record_id: str
) -> FallbackComparison:
    """Both Forecasts of one change and the expected cost the fallback saves; ValueError when either is unpriced.

    The difference is taken at the low inputs and at the high inputs, never across opposite ends, which would mix
    assumptions; either may be the smaller, so they are stored in order.
    """
    before, after = without.cost, with_fallback.cost
    if before is None or after is None:
        raise ValueError("the change has no Cost at Risk to compare: the cost model needs pricing and a priced pair")
    low, high = sorted(
        (round(before.expected.low - after.expected.low, 2), round(before.expected.high - after.expected.high, 2))
    )
    unmeasured = "unmeasured" in (before.expected.label, after.expected.label)
    return FallbackComparison(
        schema_version=1,
        as_of=as_of,
        what_if_record_id=what_if_record_id,
        without_fallback=without,
        with_fallback=with_fallback,
        difference=CostDifference(low=low, high=high, label="unmeasured" if unmeasured else "assumed"),
    )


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


class _Total:
    """A running low-high sum of money, and the `pricing` keys it used."""

    def __init__(self) -> None:
        self.low = 0.0
        self.high = 0.0
        self.keys: set[str] = set()

    def add(self, low: float, high: float, *keys: str) -> None:
        self.low += low
        self.high += high
        self.keys.update(keys)


def _cost_at_risk(
    durations: tuple[ScenarioDurations, ...], pricing: Pricing, tier: str, irreversible: bool
) -> CostAtRisk:
    """The Cost at Risk over `durations` (sorted by pair), for the tier and reversibility the tier result gave."""
    services: dict[str, list[ScenarioDurations]] = {}
    for entry in durations:
        services.setdefault(entry.business_service, []).append(entry)
    band = getattr(pricing.failure_probability, tier)
    table = getattr(pricing.scenario_weights, tier)
    weights = {name: getattr(table, name) for name in SCENARIOS}
    if irreversible:  # the likely scenario assumes a rollback
        weights["bad"] = min(1.0, round(weights["bad"] + weights["likely"], 10))
        weights["likely"] = 0.0

    totals = {name: _scenario_total(name, services, durations, pricing) for name in SCENARIOS}
    records = {name: {getattr(e, name).source.record_id for e in durations} - {None} for name in SCENARIOS}
    unmeasured = {name: any(getattr(e, name).source.label == "unmeasured" for e in durations) for name in SCENARIOS}
    costs = {
        name: _money(totals[name].low, totals[name].high, unmeasured[name], totals[name].keys, records[name])
        for name in SCENARIOS
    }
    weighted = [name for name in SCENARIOS if weights[name] > 0]
    expected = _money(
        band.low * sum(weights[name] * totals[name].low for name in weighted),
        band.high * sum(weights[name] * totals[name].high for name in weighted),
        any(unmeasured[name] for name in weighted),
        {f"failure_probability.{tier}", f"scenario_weights.{tier}"}.union(*(totals[name].keys for name in weighted)),
        set().union(*(records[name] for name in weighted)),
    )
    return CostAtRisk(
        currency=pricing.currency,
        failure_probability=ProbabilityBand(low=band.low, high=band.high, label=band.label),
        weights=AppliedWeights(**weights, label=table.label),
        irreversible=irreversible,
        **costs,
        expected=expected,
        worst_case=costs["bad"],
        services=tuple(_service_breach(service, pairs) for service, pairs in services.items()),
        services_without_pricing=tuple(s for s in services if s not in pricing.business_services),
    )


def _money(low: float, high: float, unmeasured: bool, keys: set[str], record_ids: set[str]) -> Money:
    return Money(
        low=round(low, 2),
        high=round(high, 2),
        label="unmeasured" if unmeasured else "assumed",
        keys=tuple(sorted(keys)),
        record_ids=tuple(sorted(record_ids)),
    )


def _longest(entries: Iterable[ScenarioDurations], scenario: str) -> SecondsRange:
    """The longest duration of `scenario` across `entries`, each end on its own: one failed change is one incident."""
    durations = [getattr(entry, scenario) for entry in entries]
    return SecondsRange(low_s=max(d.low_s for d in durations), high_s=max(d.high_s for d in durations))


def _service_breach(service: str, pairs: list[ScenarioDurations]) -> ServiceBreach:
    tolerance = pairs[0].impact_tolerance_s  # the same for every pair of one Business Service
    beyond: dict[str, SecondsRange | None] = dict.fromkeys(SCENARIOS)
    if tolerance is not None:
        for name in SCENARIOS:
            longest = _longest(pairs, name)
            beyond[name] = SecondsRange(
                low_s=max(0.0, longest.low_s - tolerance), high_s=max(0.0, longest.high_s - tolerance)
            )
    return ServiceBreach(business_service=service, impact_tolerance_s=tolerance, **beyond)


def _credit(steps: tuple[CreditStep, ...], beyond_s: float) -> tuple[float, float]:
    """The range of the highest step whose `beyond_min` is strictly below the minutes beyond tolerance, else 0."""
    owed = [step for step in steps if step.beyond_min < beyond_s / 60]
    return (owed[-1].low, owed[-1].high) if owed else (0.0, 0.0)


def _scenario_total(
    scenario: str,
    services: Mapping[str, list[ScenarioDurations]],
    durations: tuple[ScenarioDurations, ...],
    pricing: Pricing,
) -> _Total:
    """(cost per minute x minutes) + one-time costs; the high end takes every input at its costliest end."""
    total = _Total()
    for service, pairs in services.items():
        inputs = pricing.business_services.get(service)
        if inputs is None:
            continue
        prefix = f"business_services.{service}"
        payments, fee = inputs.payments_per_minute, inputs.fee_per_payment
        lost: list[tuple[float, float]] = []
        for entry in pairs:
            override = pricing.components.get(entry.component)
            if override is not None and override.recapture_rate is not None:
                recapture, key = override.recapture_rate, f"components.{entry.component}.recapture_rate"
            else:
                recapture, key = inputs.recapture_rate, f"{prefix}.recapture_rate"
            duration = getattr(entry, scenario)
            lost.append(
                (
                    payments.low * fee.low * (1 - recapture.high) * duration.low_s / 60,
                    payments.high * fee.high * (1 - recapture.low) * duration.high_s / 60,
                )
            )
            total.keys.add(key)
        total.add(
            max(low for low, _ in lost),
            max(high for _, high in lost),
            f"{prefix}.payments_per_minute",
            f"{prefix}.fee_per_payment",
        )

        longest = _longest(pairs, scenario)
        customers, support = inputs.affected_customers, pricing.support
        contacts, contact_cost = support.contacts_per_customer_minute, support.cost_per_contact
        total.add(
            customers.low * contacts.low * contact_cost.low * longest.low_s / 60,
            customers.high * contacts.high * contact_cost.high * longest.high_s / 60,
            f"{prefix}.affected_customers",
            "support.contacts_per_customer_minute",
            "support.cost_per_contact",
        )

        tolerance = pairs[0].impact_tolerance_s
        if tolerance is not None:
            total.add(
                _credit(inputs.sla_credits, longest.low_s - tolerance)[0],
                _credit(inputs.sla_credits, longest.high_s - tolerance)[1],
                f"{prefix}.sla_credits",
            )

    longest = _longest(durations, scenario)
    staff = pricing.productivity
    total.add(
        staff.headcount.low * staff.hourly_rate.low * staff.degradation_factor.low * longest.low_s / 3600,
        staff.headcount.high * staff.hourly_rate.high * staff.degradation_factor.high * longest.high_s / 3600,
        "productivity.headcount",
        "productivity.hourly_rate",
        "productivity.degradation_factor",
    )
    labor = pricing.incident_labor
    responders, rate = getattr(labor.responders, scenario), labor.loaded_hourly_rate
    total.add(
        responders.low * longest.low_s / 3600 * rate.low * labor.follow_up_multiplier.low,
        responders.high * longest.high_s / 3600 * rate.high * labor.follow_up_multiplier.high,
        f"incident_labor.responders.{scenario}",
        "incident_labor.loaded_hourly_rate",
        "incident_labor.follow_up_multiplier",
    )
    infra = getattr(pricing.infra, scenario)
    total.add(infra.low, infra.high, f"infra.{scenario}")
    for component in sorted({entry.component for entry in durations}):
        inputs = pricing.components.get(component)
        if inputs is None or inputs.data_repair_hours is None:
            continue
        hours = getattr(inputs.data_repair_hours, scenario)
        total.add(
            hours.low * rate.low,
            hours.high * rate.high,
            f"components.{component}.data_repair_hours.{scenario}",
            "incident_labor.loaded_hourly_rate",
        )
    return total
