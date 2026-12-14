"""Pipeline SLO arithmetic: SLI points in, attainment and error budget out."""

import datetime
import json
from collections.abc import Iterable, Sequence
from fractions import Fraction

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.slo import SliPoint, SloDefinition, SloStatus, WorkflowRun
from recoverable.core.status import DependencyStatus, StatusReport

_PLACES = 6


def evaluate(
    slos: Sequence[SloDefinition], points: Iterable[SliPoint], as_of: datetime.datetime
) -> tuple[SloStatus, ...]:
    """Each SLO's status over the points whose `day` is in `[as_of - window_days, as_of]`."""
    today = as_of.astimezone(datetime.UTC).date()
    points = tuple(points)
    return tuple(_status(slo, points, today) for slo in slos)


def _status(slo: SloDefinition, points: tuple[SliPoint, ...], today: datetime.date) -> SloStatus:
    oldest = today - datetime.timedelta(days=slo.window_days)
    inside = [p for p in points if p.sli == slo.sli and oldest <= p.day <= today]
    events = len(inside)
    bad = sum(1 for p in inside if not p.good)
    allowed = (1 - Fraction(str(slo.target))) * events
    if events == 0:
        attainment, remaining = None, Fraction(1)
    else:
        attainment = Fraction(events - bad, events)
        if allowed == 0:
            remaining = Fraction(1 if bad == 0 else 0)
        else:
            remaining = max(Fraction(0), (allowed - bad) / allowed)
    return SloStatus(
        id=slo.id,
        sli=slo.sli,
        target=slo.target,
        window_days=slo.window_days,
        events=events,
        bad_seen=bad,
        bad_allowed=_round(allowed),
        attainment=None if attainment is None else _round(attainment),
        remaining_budget=_round(remaining),
        seeded=any(p.seeded for p in inside),
    )


def _round(value: Fraction) -> float:
    return round(float(value), _PLACES)


def sli_point_schema() -> dict[str, object]:
    """The JSON Schema of one SLI point."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **SliPoint.model_json_schema()}


def point_line(point: SliPoint) -> str:
    """One point as one line of JSON with sorted keys."""
    return json.dumps(point.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


def points_to_bytes(points: Iterable[SliPoint]) -> bytes:
    """Canonical JSONL: one line per point ordered by day, sli, run_id; trailing newline."""
    ordered = sorted(
        points,
        key=lambda p: (p.day, p.sli, p.run_id is not None, p.run_id or 0, point_line(p)),
    )
    return "".join(f"{point_line(p)}\n" for p in ordered).encode()


def parse_points(data: bytes) -> tuple[SliPoint, ...]:
    """Read JSONL; raise ValueError naming the line at fault."""
    points = []
    for number, line in enumerate(data.decode("utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            points.append(SliPoint.model_validate_json(line))
        except ValueError as error:
            raise ValueError(f"line {number}: {error}") from error
    return tuple(points)


_NOT_COUNTED = frozenset({"cancelled", "skipped"})


def harvest_points(runs: Iterable[WorkflowRun], day: datetime.date, threshold_seconds: float) -> tuple[SliPoint, ...]:
    """A latency and a success point per run; none for a cancelled or skipped run.

    Latency is good strictly under the threshold. Every conclusion but `success` is a bad success point.
    """
    points = []
    for run in runs:
        if run.conclusion in _NOT_COUNTED:
            continue
        seconds = (run.updated_at - run.run_started_at).total_seconds()
        ok = run.conclusion == "success"
        for sli, value, good in (
            ("check-latency", seconds, seconds < threshold_seconds),
            ("check-success", 1.0 if ok else 0.0, ok),
        ):
            points.append(
                SliPoint(
                    schema_version=1,
                    sli=sli,
                    day=day,
                    run_id=run.id,
                    value=value,
                    good=good,
                    as_of=run.updated_at,
                    seeded=False,
                )
            )
    return tuple(points)


def day_end(day: datetime.date) -> datetime.datetime:
    """The last instant of the UTC `day`: the `as_of` its freshness point is judged at."""
    return datetime.datetime.combine(day, datetime.time.max, tzinfo=datetime.UTC)


def freshness_point(report: StatusReport, day: datetime.date) -> SliPoint:
    """The day's evidence-freshness point: good when `report`, computed at `day_end(day)`, has no Stale dependency."""
    stale = sum(1 for d in report.dependencies if d.status is DependencyStatus.STALE)
    return SliPoint(
        schema_version=1,
        sli="evidence-freshness",
        day=day,
        run_id=None,
        value=float(stale),
        good=stale == 0,
        as_of=day_end(day),
        seeded=False,
    )
