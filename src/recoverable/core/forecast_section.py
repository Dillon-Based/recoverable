"""The Change Cost Forecast section of the Resilience Check comment, formatted from a `Forecast` (AD-6, AD-11).

`core.check` decides what the comment holds; this module only formats the Forecast it is given, so it reads no
`core.forecast` and stays pure.
"""

from __future__ import annotations

from collections.abc import Sequence

from recoverable.core.model.forecast import (
    SCENARIOS,
    CostAtRisk,
    Duration,
    Forecast,
    Money,
    ScenarioDurations,
    SecondsRange,
    ServiceBreach,
)
from recoverable.core.policy_input import CHANGE_RISK_TIER

FORECAST_TITLE = "Change Cost Forecast"
SCORES_THE_PLAN = (
    "The Change Risk Tier scores the planned resource changes themselves, not changes to the dependency graph."
)
NOTHING_PRICED = "No Business Service is in the Blast Radius of a changed Component, so nothing is priced."
DURATIONS_LEAD = "Failure Scenario durations, each with its source:"
BREACH_LEAD = "Minutes beyond Impact Tolerance (from the base Catalog), each with its duration's source:"
NO_BASE_TOLERANCE = "no base Impact Tolerance"
UNPRICED_LEAD = "Unpriced, so in no figure here: "
COST_LEAD = "Cost at Risk, each figure beside the minutes beyond Impact Tolerance:"
INVENTED = "Every money input is invented for a synthetic estate, not measured."
CONTROLS_LEAD = "Expected controls (advisory):"

_TIER_NAMES = {"low": "Low", "medium": "Medium", "high": "High"}


def percent(value: float) -> str:
    """A fraction as a percentage to one decimal, such as `98.9%`."""
    return f"{value * 100:.1f}%"


def _span(low: str, high: str) -> str:
    """`low-high` with an en dash, or one figure when both ends print alike."""
    return low if high == low else f"{low}\u2013{high}"


def _seconds(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def _duration(duration: Duration) -> str:
    """`low-high s` with an en dash (one figure when they are equal), then its label, the anchor record and any note."""
    # Compared as printed, so 359.96-360 shows one figure.
    figure = _span(_seconds(duration.low_s), _seconds(duration.high_s))
    source = duration.source
    details = [source.label]
    if source.record_id is not None:
        details.append(f"record `{source.record_id}`")
    details += [f"`{key}`" for key in source.keys]
    text = f"{figure} s ({', '.join(details)}"
    return f"{text}; {source.note})" if source.note else f"{text})"


def _minutes(seconds: float) -> str:
    """`seconds` as minutes to one decimal; a breach too small to print is `<0.1`, never `0`."""
    if seconds == 0:
        return "0"
    minutes = seconds / 60
    return "<0.1" if minutes < 0.1 else f"{minutes:.1f}".removesuffix(".0")


def _beyond_minutes(beyond: SecondsRange) -> str:
    """`low-high min` with an en dash (one figure when they print alike)."""
    return f"{_span(_minutes(beyond.low_s), _minutes(beyond.high_s))} min"


def _breach(beyond: SecondsRange, duration: Duration) -> str:
    """The minutes beyond Impact Tolerance, then the duration's source label."""
    return f"{_beyond_minutes(beyond)} ({duration.source.label})"


def _breach_row(entry: ScenarioDurations) -> str:
    beyond = entry.beyond_tolerance
    if beyond is None or entry.impact_tolerance_s is None:  # set or null together
        tolerance, cells = "none", [NO_BASE_TOLERANCE] * len(SCENARIOS)
    else:
        tolerance = f"{_seconds(entry.impact_tolerance_s)} s"
        cells = [_breach(getattr(beyond, name), getattr(entry, name)) for name in SCENARIOS]
    return f"| `{entry.business_service}` | `{entry.component}` | {tolerance} | {' | '.join(cells)} |"


def _money(money: Money, currency: str) -> str:
    """Both ends of the range, even when equal, then its label."""
    return f"{currency} {money.low:,.2f}\u2013{money.high:,.2f} ({money.label})"


def _service_cell(service: ServiceBreach, scenarios: Sequence[str]) -> str:
    """The minutes `service` runs beyond Impact Tolerance, over the span of `scenarios`."""
    spans = [beyond for name in scenarios if (beyond := getattr(service, name)) is not None]
    if not spans:  # no base Impact Tolerance
        return NO_BASE_TOLERANCE
    return _beyond_minutes(SecondsRange(low_s=min(s.low_s for s in spans), high_s=max(s.high_s for s in spans)))


def _cost_text(cost: CostAtRisk, tier: str) -> list[str]:
    """The Cost at Risk table, every money figure beside each Business Service's breach, then its notes."""
    weighted = [name for name in SCENARIOS if getattr(cost.weights, name) > 0]
    rows = [
        (name.capitalize(), percent(getattr(cost.weights, name)), getattr(cost, name), [name]) for name in SCENARIOS
    ]
    rows += [
        ("Expected cost", "\u2014", cost.expected, weighted),
        ("Worst case (bad, not weighted)", "\u2014", cost.worst_case, ["bad"]),
    ]
    headings = "".join(f" `{service.business_service}` beyond tolerance |" for service in cost.services)
    band = cost.failure_probability
    notes = [
        f"Failure probability at tier {_TIER_NAMES[tier]}: {percent(band.low)}\u2013{percent(band.high)} "
        f"({band.label}). Scenario weights: {cost.weights.label}.",
        INVENTED,
    ]
    if cost.irreversible:
        notes.append(
            "The change cannot be rolled back (`irreversible-change`), so the whole likely weight moves to bad."
        )
    notes += [
        f"`{service}` has no `pricing.business_services` entry, so no lost payments, support load or SLA credits "
        "are priced for it."
        for service in cost.services_without_pricing
    ]
    notes += [
        f"`{service.business_service}` has {NO_BASE_TOLERANCE}, so no SLA credits are priced for it."
        for service in cost.services
        if service.impact_tolerance_s is None
    ]
    return [
        "",
        COST_LEAD,
        "",
        f"| Failure Scenario | Weight | Cost |{headings}",
        f"| --- | --- | --- |{' --- |' * len(cost.services)}",
        *(
            f"| {label} | {weight} | {_money(money, cost.currency)} |"
            + "".join(f" {_service_cell(service, scenarios)} |" for service in cost.services)
            for label, weight, money, scenarios in rows
        ),
        "",
        *(f"- {note}" for note in notes),
    ]


def _durations_text(forecast: Forecast) -> list[str]:
    """The Failure Scenario durations table and the cost model's statement, then the minutes beyond Impact Tolerance,
    the Cost at Risk (with `pricing`) and the unpriced flags; nothing without a cost model.
    """
    if forecast.cost_model_version is None:
        return []
    if not forecast.durations:
        return ["", NOTHING_PRICED]
    rows = [
        f"| `{entry.business_service}` | `{entry.component}` | "
        f"{_duration(entry.contained)} | {_duration(entry.likely)} | {_duration(entry.bad)} |"
        for entry in forecast.durations
    ]
    return [
        "",
        DURATIONS_LEAD,
        "",
        "| Business Service | Component | Contained | Likely | Bad |",
        "| --- | --- | --- | --- | --- |",
        *rows,
        "",
        f"`cost-model.yaml` version {forecast.cost_model_version}: {forecast.cost_model_statement}",
        "",
        BREACH_LEAD,
        "",
        "| Business Service | Component | Impact Tolerance | Contained | Likely | Bad |",
        "| --- | --- | --- | --- | --- | --- |",
        *(_breach_row(entry) for entry in forecast.durations),
        *([] if forecast.cost is None else _cost_text(forecast.cost, forecast.tier)),
        "",
        f"{UNPRICED_LEAD}{', '.join(forecast.unpriced)}.",
    ]


def render(forecast: Forecast, graph_unchanged: bool, controls: Sequence[str] = ()) -> str:
    """The section's text, without its heading, rendered from the Forecast.

    `graph_unchanged` opens it with `SCORES_THE_PLAN`; `controls` are the tier-control findings, already rendered as
    list lines, that end it under `CONTROLS_LEAD`.
    """
    lines = [SCORES_THE_PLAN, ""] if graph_unchanged else []
    lines.append(
        f"Change Risk Tier: **{_TIER_NAMES[forecast.tier]}** (`{CHANGE_RISK_TIER}` {forecast.change_risk_tier_version})"
    )
    if forecast.signals:
        lines += ["", *(f"- `{signal.id}`: {signal.message}" for signal in forecast.signals)]
    lines += _durations_text(forecast)
    if controls:
        lines += ["", CONTROLS_LEAD, "", *controls]
    return "\n".join(lines)
