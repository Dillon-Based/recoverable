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
