"""The Resilience Check's Assessment of one proposed change (AD-1): the comment, its Policy Findings, its Change Cost
Forecast and whether it gates.

Graphs, catalog, templates, records, SLOs, planned values, tier data, the cost model, the base catalog and `as_of` come in; Policies are evaluated
through a PolicyEvaluator port, so this module stays pure.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from recoverable.core.forecast import SCENARIOS
from recoverable.core.forecast import forecast as build_forecast
from recoverable.core.graph import concentration_risks, critical_blast_radius
from recoverable.core.model.catalog import Catalog, MissingDependencies
from recoverable.core.model.forecast import (
    CostAtRisk,
    CostModel,
    Duration,
    Forecast,
    Money,
    ScenarioDurations,
    SecondsRange,
    ServiceBreach,
)
from recoverable.core.model.graph import Graph
from recoverable.core.policy_input import (
    CHANGE_RISK_TIER,
    TIER_CONTROL_PREFIX,
    PlannedValues,
    PolicyEvaluator,
    PolicyFinding,
    TierResult,
)
from recoverable.core.policy_input import build as build_policy_input
from recoverable.core.runbook import diff
from recoverable.core.slo import evaluate
from recoverable.core.status import DependencyStatus, dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.record import Record
    from recoverable.core.model.slo import SliPoint, SloDefinition

MARKER = "<!-- recoverable:resilience-check -->"
GATING = "gating"
NO_CHANGE = "No change to the resilience of any Business Service."
POLICY_URL = "https://github.com/Dillon-Based/recoverable/blob/main/docs/error-budget-policy.md"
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

Section = tuple[str, str]
Side = Literal["base", "head"]


class InvalidGraph(ValueError):
    """The base or head graph does not fit the catalog; `side` says which, and the cause says why."""

    def __init__(self, side: Side, cause: MissingDependencies) -> None:
        super().__init__(str(cause))
        self.side: Side = side


class TierResultCount(ValueError):
    """The Policies gave a number of `change-risk-tier` results the tier data rules out: an internal error."""


@dataclass(frozen=True)
class Assessment:
    """The Resilience Check's result for one proposed change: the comment, the Policy Findings in it and the Forecast.

    The Forecast is advisory: `gates` never reads it.
    """

    comment: str
    findings: tuple[PolicyFinding, ...]
    forecast: Forecast | None = None

    @property
    def gates(self) -> bool:
        """Whether the check fails: any Policy Finding is gating."""
        return _gating(self.findings)


def _runbook_diffs(
    base: Graph, head: Graph, catalog: Catalog, templates: dict[str, str], as_of: datetime, records: tuple
) -> Section | None:
    diffs = diff(base, head, catalog, templates, as_of, records)
    if not diffs:
        return None
    blocks = (f"### `{service}`\n\n```diff\n{text.rstrip(chr(10))}\n```" for service, text in diffs.items())
    return "Runbook Diffs", "\n\n".join(blocks)


def _untested(head: Graph, as_of: datetime, records: tuple) -> Section | None:
    lines: list[str] = []
    current = None
    for state in dependency_statuses(head, records, as_of=as_of).dependencies:
        if state.status is not DependencyStatus.UNTESTED:
            continue
        if state.business_service != current:
            current = state.business_service
            lines.append(f"### `{current}`\n")
        lines.append(f"- `{state.component}`")
    return ("Untested Dependencies", "\n".join(lines)) if lines else None


def _concentration(base: Graph, head: Graph) -> Section | None:
    new = sorted(set(concentration_risks(head)) - set(concentration_risks(base)))
    services = critical_blast_radius(head)
    lines = [f"- `{component}`: " + ", ".join(f"`{s}`" for s in services[component]) for component in new]
    return ("Concentration Risks", "\n".join(lines)) if lines else None


def _gating(findings: Iterable[PolicyFinding]) -> bool:
    """Whether any Policy Finding is gating: it adds the comment's failed line and fails the check."""
    return any(f.severity == GATING for f in findings)


def _finding_line(finding: PolicyFinding) -> str:
    """One Policy Finding as a list line, the same in Policy Findings and under the forecast's expected controls."""
    gating = "**GATING** " if finding.severity == GATING else ""
    return f"- {gating}`{finding.policy_id}` ({finding.severity}): {finding.message}"


def _policy_findings(findings: Iterable[PolicyFinding]) -> Section | None:
    findings = tuple(findings)
    lines = [_finding_line(f) for f in findings]
    if _gating(findings):
        lines += ["", "**The check failed because of the gating Policy Findings above.**"]
    return ("Policy Findings", "\n".join(lines)) if findings else None


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def _error_budget(slos: Sequence[SloDefinition], points: Iterable[SliPoint], as_of: datetime) -> Section | None:
    """One line per Pipeline SLO whose remaining budget is 0 at `as_of`, then the policy link; advisory only."""
    lines = [
        f"- `{status.id}`: attainment {_percent(status.attainment)} against a target of {_percent(status.target)}; "
        f"budget exhausted{' (seeded)' if status.seeded else ''}"
        for status in evaluate(slos, points, as_of)
        if status.remaining_budget == 0 and status.attainment is not None
    ]
    if not lines:
        return None
    lines += ["", f"See the [error budget policy]({POLICY_URL}) for the response."]
    return "Error budget", "\n".join(lines)


_TIER_NAMES = {"low": "Low", "medium": "Medium", "high": "High"}


def _seconds(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def _duration(duration: Duration) -> str:
    """`low-high s` with an en dash (one figure when they are equal), then its label, the anchor record and any note."""
    figure, high = _seconds(duration.low_s), _seconds(duration.high_s)
    if high != figure:  # compared as printed, so 359.96-360 shows one figure
        figure += f"\u2013{high}"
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
    figure, high = _minutes(beyond.low_s), _minutes(beyond.high_s)
    if high != figure:
        figure += f"\u2013{high}"
    return f"{figure} min"


def _breach(beyond: SecondsRange, duration: Duration) -> str:
    """The minutes beyond Impact Tolerance, then the duration's source label."""
    return f"{_beyond_minutes(beyond)} ({duration.source.label})"


def _breach_row(entry: ScenarioDurations) -> str:
    beyond = entry.beyond_tolerance
    if beyond is None or entry.impact_tolerance_s is None:  # set or null together
        tolerance, cells = "none", [NO_BASE_TOLERANCE] * 3
    else:
        tolerance = f"{_seconds(entry.impact_tolerance_s)} s"
        cells = [
            _breach(beyond.contained, entry.contained),
            _breach(beyond.likely, entry.likely),
            _breach(beyond.bad, entry.bad),
        ]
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
        (name.capitalize(), _percent(getattr(cost.weights, name)), getattr(cost, name), [name]) for name in SCENARIOS
    ]
    rows += [
        ("Expected cost", "\u2014", cost.expected, weighted),
        ("Worst case (bad, not weighted)", "\u2014", cost.worst_case, ["bad"]),
    ]
    headings = "".join(f" `{service.business_service}` beyond tolerance |" for service in cost.services)
    band = cost.failure_probability
    notes = [
        f"Failure probability at tier {_TIER_NAMES[tier]}: {_percent(band.low)}\u2013{_percent(band.high)} "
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


def _forecast_text(forecast: Forecast, graph_unchanged: bool, controls: Sequence[PolicyFinding] = ()) -> str:
    """The section's text, rendered from the Forecast, then the tier-control findings under `CONTROLS_LEAD`."""
    lines = [SCORES_THE_PLAN, ""] if graph_unchanged else []
    lines.append(
        f"Change Risk Tier: **{_TIER_NAMES[forecast.tier]}** (`{CHANGE_RISK_TIER}` {forecast.change_risk_tier_version})"
    )
    if forecast.signals:
        lines += ["", *(f"- `{signal.id}`: {signal.message}" for signal in forecast.signals)]
    lines += _durations_text(forecast)
    if controls:
        lines += ["", CONTROLS_LEAD, "", *(_finding_line(finding) for finding in controls)]
    return "\n".join(lines)


def _comment(
    base: Graph,
    head: Graph,
    catalog: Catalog,
    templates: dict[str, str],
    as_of: datetime,
    records: Iterable[Record] = (),
    findings: Iterable[PolicyFinding] = (),
    *,
    slos: Sequence[SloDefinition] = (),
    points: Iterable[SliPoint] = (),
    forecast: Forecast | None = None,
) -> str:
    """The comment, starting with `MARKER`; sections with nothing to say are left out.

    The Error budget section says nothing about Business Service resilience, so when it is the only
    section the no-change line still comes first. The Change Cost Forecast section is always last, so the
    comment without it is an exact prefix of the comment with it; when no section before it speaks about
    Business Service resilience, it opens by saying the tier scores the planned change itself. Advisory tier-control
    findings end the forecast section, so everything before it is the comment without them; a gating one, or any
    with no forecast, stays in Policy Findings.
    """
    records = tuple(records)
    findings = tuple(findings)
    controls = (
        ()
        if forecast is None
        else tuple(f for f in findings if f.policy_id.startswith(TIER_CONTROL_PREFIX) and f.severity != GATING)
    )
    others = tuple(f for f in findings if f not in controls)
    candidates = (
        _runbook_diffs(base, head, catalog, templates, as_of, records),
        _untested(head, as_of, records),
        _concentration(base, head),
        _policy_findings(others),
    )
    sections = [section for section in candidates if section is not None]
    budget = _error_budget(slos, points, as_of)
    if budget is not None:
        sections.append(budget)
    if not sections:
        comment = f"{MARKER}\n{NO_CHANGE}\n"
    else:
        body = "\n\n".join(f"## {title}\n\n{text}" for title, text in sections)
        lead = f"{NO_CHANGE}\n\n" if sections == [budget] else "\n"
        comment = f"{MARKER}\n{lead}{body}\n"
    if forecast is None:
        return comment
    text = _forecast_text(forecast, graph_unchanged=sections in ([], [budget]), controls=controls)
    return f"{comment}\n## {FORECAST_TITLE}\n\n{text}\n"


def _tier(policy_input: Mapping[str, Any], tiers: Sequence[TierResult]) -> TierResult | None:
    """The one Change Risk Tier result, or None when the policy input has no tier data (a base from before it).

    Raises TierResultCount when the input has tier data and the Policies gave other than exactly one result,
    or has none and they gave any.
    """
    if policy_input["change_risk_tier"] is None:
        if tiers:
            raise TierResultCount(f"{len(tiers)} {CHANGE_RISK_TIER} result(s) without tier data; expected none")
        return None
    if len(tiers) != 1:
        raise TierResultCount(f"{len(tiers)} {CHANGE_RISK_TIER} results with tier data; expected exactly one")
    return tiers[0]


@dataclass(frozen=True)
class Scored:
    """What scoring a change gives: the Policy Findings and the Forecast (None when it has none)."""

    findings: tuple[PolicyFinding, ...]
    forecast: Forecast | None


def _tolerances(catalog: Catalog | None) -> dict[str, float]:
    """Each Business Service's Impact Tolerance in seconds; one the Catalog gives none is left out."""
    if catalog is None:
        return {}
    return {
        service_id: float(service.impact_tolerance.seconds)
        for service_id, service in catalog.services.items()
        if service.impact_tolerance is not None
    }


def score(
    base: Graph,
    head: Graph,
    catalog: Catalog,
    evaluate: PolicyEvaluator,
    *,
    as_of: datetime,
    records: Iterable[Record] = (),
    planned_resources: Iterable[dict] = (),
    base_planned: PlannedValues | None = None,
    head_planned: PlannedValues | None = None,
    tier_data: Mapping[str, Any] | None = None,
    cost_model: CostModel | None = None,
    base_catalog: Catalog | None = None,
    labels: Iterable[str] = (),
) -> Scored:
    """Score the change from `base` to `head` (AD-8): the Policy Findings and the Forecast, from the same inputs.

    Raises InvalidGraph when either graph lacks a Dependency the catalog declares, before any Policy runs, and
    TierResultCount when the Policies' tier results do not fit the tier data. The arguments are those of `assess`.
    """
    sides: tuple[tuple[Side, Graph], ...] = (("base", base), ("head", head))
    for side, graph in sides:
        try:
            catalog.require_dependencies(graph)
        except MissingDependencies as exc:
            raise InvalidGraph(side, exc) from exc
    records = tuple(records)
    policy_input = build_policy_input(
        base,
        head,
        catalog,
        as_of,
        records,
        planned_resources,
        base_planned=base_planned,
        head_planned=head_planned,
        tier_data=tier_data,
        labels=labels,
    )
    results = evaluate(policy_input)
    tier = _tier(policy_input, results.tiers)
    forecast = (
        None
        if tier is None
        else build_forecast(
            {key: value for key, value in policy_input.items() if key != "labels"},
            tier,
            records=records,
            cost_model=cost_model,
            as_of=as_of,
            base_tolerances=_tolerances(base_catalog),
        )
    )
    return Scored(tuple(results.findings), forecast)


def assess(
    base: Graph,
    head: Graph,
    catalog: Catalog,
    evaluate: PolicyEvaluator,
    *,
    as_of: datetime,
    templates: dict[str, str],
    records: Iterable[Record] = (),
    slos: Sequence[SloDefinition] = (),
    points: Iterable[SliPoint] = (),
    planned_resources: Iterable[dict] = (),
    base_planned: PlannedValues | None = None,
    head_planned: PlannedValues | None = None,
    tier_data: Mapping[str, Any] | None = None,
    cost_model: CostModel | None = None,
    base_catalog: Catalog | None = None,
    labels: Iterable[str] = (),
) -> Assessment:
    """Assess the change from `base` to `head`; the same arguments and Policies give the same Assessment.

    Raises InvalidGraph when either graph lacks a Dependency the catalog declares, before any Policy runs.
    `planned_resources` are the head plan's taggable resources; a check from graphs has none.
    `base_planned` and `head_planned` are the plans' planned values by address and `tier_data` the base's
    `change-risk-tier` data, or None when the base has none (then there is no forecast). `cost_model` is the base's
    `cost-model.yaml`, or None when the base has none (then the forecast holds the tier alone). `base_catalog` is the
    base's `services.yaml`, the only source of the forecast's Impact Tolerances (`catalog` never stands in for it);
    None means no tolerances. `labels` are the pull request's label names: only the tier-control Policies read them,
    and `core.forecast` never receives them, so they never move the tier or the forecast.
    Raises TierResultCount when the Policies' tier results do not fit the tier data.
    Errors from `evaluate` and from rendering the templates pass through unchanged.
    """
    records = tuple(records)
    scored = score(
        base,
        head,
        catalog,
        evaluate,
        as_of=as_of,
        records=records,
        planned_resources=planned_resources,
        base_planned=base_planned,
        head_planned=head_planned,
        tier_data=tier_data,
        cost_model=cost_model,
        base_catalog=base_catalog,
        labels=labels,
    )
    findings, forecast = scored.findings, scored.forecast
    comment = _comment(
        base, head, catalog, templates, as_of, records, findings, slos=slos, points=points, forecast=forecast
    )
    return Assessment(comment, findings, forecast)
