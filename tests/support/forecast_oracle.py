"""An independent recompute of the Forecast's Failure Scenario durations (test design R-008).

It imports nothing from `recoverable.core.forecast` (a test asserts this) and reads the cost model as the raw
YAML document, so a wrong rule in `core.forecast` cannot make it agree. The rules are restated from the story plan:

- contained: the worst `disruption_duration_s` across the named Experiment Record's Results; when that record was
  aborted, up to the abort ceiling; with no record, the `unmeasured_default_s` range;
- likely: 1 s (one Probe interval) + `alerting_delay_s` + `manual_rollback_s`;
- bad: the abort ceiling x `fix_forward_multiplier`, where the ceiling is min(2 x the strictest Impact Tolerance,
  600) over the named record's Results, or over the fallback tolerances when no record is named (600 with none);
- beyond Impact Tolerance: max(0, seconds - tolerance) at each end, with the base Catalog's tolerance.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

CEILING_CAP_S = 600.0
PROBE_INTERVAL_S = 1.0

Range = tuple[float, float]


def _ceiling(tolerances: Iterable[float]) -> float:
    tolerances = list(tolerances)
    return min(2 * min(tolerances), CEILING_CAP_S) if tolerances else CEILING_CAP_S


def _range(cost_model: Mapping[str, Any], key: str) -> Range:
    entry = cost_model["durations"][key]
    return float(entry["low"]), float(entry["high"])


def recompute(
    entry: Mapping[str, Any], records_by_id: Mapping[str, Any], cost_model: Mapping[str, Any], fallback: Iterable[float]
) -> dict[str, Range]:
    """Each scenario's (low, high) of one Forecast `durations[]` entry (as JSON), from the sources it names alone.

    `fallback` is the Catalog Impact Tolerances of the pair's Blast Radius, used when `bad` names no record.
    """
    contained_source = entry["contained"]["source"]
    if contained_source["record_id"] is None:
        assert contained_source["keys"] == ["unmeasured_default_s"]
        contained = _range(cost_model, "unmeasured_default_s")
    else:
        record = records_by_id[contained_source["record_id"]]
        worst = max(result.disruption_duration_s for result in record.body.results)
        if record.body.aborted:
            contained = (worst, max(worst, _ceiling(r.impact_tolerance_s for r in record.body.results)))
        else:
            contained = (worst, worst)

    alerting, rollback = _range(cost_model, "alerting_delay_s"), _range(cost_model, "manual_rollback_s")
    assert sorted(entry["likely"]["source"]["keys"]) == ["alerting_delay_s", "manual_rollback_s"]
    likely = (PROBE_INTERVAL_S + alerting[0] + rollback[0], PROBE_INTERVAL_S + alerting[1] + rollback[1])

    bad_source = entry["bad"]["source"]
    assert bad_source["keys"] == ["fix_forward_multiplier"]
    if bad_source["record_id"] is None:
        ceiling = _ceiling(fallback)
    else:
        ceiling = _ceiling(r.impact_tolerance_s for r in records_by_id[bad_source["record_id"]].body.results)
    low, high = _range(cost_model, "fix_forward_multiplier")
    return {"contained": contained, "likely": likely, "bad": (ceiling * low, ceiling * high)}


def breach(durations: Mapping[str, Range], tolerance: float) -> dict[str, Range]:
    """Each scenario's (low, high) seconds beyond `tolerance`, from the recomputed `durations`."""
    return {name: (max(0.0, low - tolerance), max(0.0, high - tolerance)) for name, (low, high) in durations.items()}


def breach_figures(entry: Mapping[str, Any]) -> dict[str, Range]:
    """The (low, high) seconds beyond tolerance of each scenario of one Forecast `durations[]` entry (as JSON)."""
    beyond = entry["beyond_tolerance"]
    return {name: (beyond[name]["low_s"], beyond[name]["high_s"]) for name in ("contained", "likely", "bad")}


def expected_anchor(records: Iterable[Any], component: str, as_of: datetime) -> str | None:
    """The `record_id` of the newest Experiment Record targeting `component` that started at or before `as_of`."""
    best = None
    for record in records:
        if record.kind != "experiment" or record.body.target_component != component:
            continue
        if record.body.started_at > as_of:
            continue
        if best is None or (record.body.started_at, record.record_id) > (best.body.started_at, best.record_id):
            best = record
    return None if best is None else best.record_id


def expected_label(statuses: Mapping[tuple[str, str], str], records: Iterable[Any], pair: tuple[str, str], as_of):
    """The contained label of `pair`: unmeasured when Untested or unanchored, else measured or the aborted lower bound."""
    records = list(records)
    anchor = expected_anchor(records, pair[1], as_of)
    if statuses[pair] == "Untested" or anchor is None:
        return "unmeasured", None
    record = next(r for r in records if r.record_id == anchor)
    return ("lower bound (aborted)" if record.body.aborted else "measured"), anchor


def figures(entry: Mapping[str, Any]) -> dict[str, Range]:
    """The (low, high) of each scenario of one Forecast `durations[]` entry (as JSON)."""
    return {name: (entry[name]["low_s"], entry[name]["high_s"]) for name in ("contained", "likely", "bad")}


# Cost at Risk, restated from the story plan and read from the raw `pricing` YAML:
#
# - a Business Service's minutes in a scenario are the longest across its pairs, each end on its own;
# - lost payments: payments/min x fee x (1 - recapture) x minutes, per pair (the Component's recapture override when it
#   has one), then the largest pair; support: customers x contacts/customer-min x cost/contact x minutes;
# - productivity, once: headcount x rate x degradation x longest minutes / 60;
# - credits: the highest step whose `beyond_min` is strictly below the minutes beyond Impact Tolerance;
# - once: responders x longest minutes / 60 x rate x follow-up, infra, and per Component repair hours x rate;
# - the high end takes every input at its costliest end (the low recapture rate);
# - expected: P(failure) x sum of P(scenario) x cost; irreversible moves the likely weight to bad.
#
# Money is returned unrounded.


def _ends(node: Mapping[str, Any]) -> Range:
    return float(node["low"]), float(node["high"])


def scenario_cost(entries: list[Mapping[str, Any]], pricing: Mapping[str, Any], scenario: str) -> Range:
    """The unrounded (low, high) cost of one scenario over Forecast `durations[]` entries (as JSON)."""
    totals = [0.0, 0.0]
    components = pricing.get("components", {})
    support, staff, labor = pricing["support"], pricing["productivity"], pricing["incident_labor"]
    rate = _ends(labor["loaded_hourly_rate"])
    longest = [max(e[scenario][key] for e in entries) / 60 for key in ("low_s", "high_s")]
    for service in {e["business_service"] for e in entries}:
        inputs = pricing["business_services"].get(service)
        if inputs is None:
            continue
        pairs = [e for e in entries if e["business_service"] == service]
        tolerance = pairs[0]["impact_tolerance_s"]
        for end, key in enumerate(("low_s", "high_s")):
            minutes = max(e[scenario][key] for e in pairs) / 60
            lost = []
            for e in pairs:
                recapture = components.get(e["component"], {}).get("recapture_rate") or inputs["recapture_rate"]
                lost.append(
                    _ends(inputs["payments_per_minute"])[end]
                    * _ends(inputs["fee_per_payment"])[end]
                    * (1 - _ends(recapture)[1 - end])
                    * e[scenario][key]
                    / 60
                )
            totals[end] += max(lost)
            totals[end] += (
                _ends(inputs["affected_customers"])[end]
                * _ends(support["contacts_per_customer_minute"])[end]
                * _ends(support["cost_per_contact"])[end]
                * minutes
            )
            if tolerance is not None:
                beyond = max(0.0, minutes - tolerance / 60)
                owed = [step for step in inputs["sla_credits"] if step["beyond_min"] < beyond]
                if owed:
                    totals[end] += _ends(max(owed, key=lambda step: step["beyond_min"]))[end]
    for end in (0, 1):
        totals[end] += (
            _ends(staff["headcount"])[end]
            * _ends(staff["hourly_rate"])[end]
            * _ends(staff["degradation_factor"])[end]
            * longest[end]
            / 60
        )
        totals[end] += (
            _ends(labor["responders"][scenario])[end]
            * longest[end]
            / 60
            * rate[end]
            * _ends(labor["follow_up_multiplier"])[end]
        )
        totals[end] += _ends(pricing["infra"][scenario])[end]
        for component in {e["component"] for e in entries}:
            repair = components.get(component, {}).get("data_repair_hours")
            if repair:
                totals[end] += _ends(repair[scenario])[end] * rate[end]
    return totals[0], totals[1]


def service_breaches(
    entries: list[Mapping[str, Any]], tolerances: Mapping[str, float]
) -> dict[str, dict[str, Range] | None]:
    """Each Business Service's (low, high) seconds beyond tolerance over its longest pair; None with no tolerance."""
    result: dict[str, dict[str, Range] | None] = {}
    for service in {entry["business_service"] for entry in entries}:
        pairs = [figures(entry) for entry in entries if entry["business_service"] == service]
        longest = {
            name: (max(p[name][0] for p in pairs), max(p[name][1] for p in pairs))
            for name in ("contained", "likely", "bad")
        }
        result[service] = breach(longest, tolerances[service]) if service in tolerances else None
    return result


def money_figures(
    entries: list[Mapping[str, Any]], cost_model: Mapping[str, Any], tier: str, *, irreversible: bool
) -> dict[str, Range]:
    """The unrounded (low, high) of every money figure of the Cost at Risk, from the raw cost model."""
    pricing = cost_model["pricing"]
    costs = {name: scenario_cost(entries, pricing, name) for name in ("contained", "likely", "bad")}
    weights = dict(pricing["scenario_weights"][tier])
    if irreversible:
        weights["bad"] += weights["likely"]
        weights["likely"] = 0.0
    band = _ends(pricing["failure_probability"][tier])
    expected = tuple(band[end] * sum(weights[name] * cost[end] for name, cost in costs.items()) for end in (0, 1))
    return {**costs, "expected": (expected[0], expected[1]), "worst_case": costs["bad"]}
