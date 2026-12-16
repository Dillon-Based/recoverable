"""The `site-data.json` export (AD-10): Coverage and Dependency Status for the report and the dashboard."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.evidence import control_statuses
from recoverable.core.graph import blast_radius, concentration_risks, critical_blast_radius
from recoverable.core.model.catalog import CompleteCatalog
from recoverable.core.model.control_map import ControlMap
from recoverable.core.model.graph import Graph
from recoverable.core.model.site_data import (
    BusinessServiceView,
    ComponentRisk,
    ComponentView,
    ControlView,
    Coverage,
    DependencyView,
    DisruptionView,
    EdgeView,
    Evidence,
    FallbackDuration,
    FallbackPairView,
    FallbackSideView,
    FallbackView,
    ForecastCostView,
    ForecastPairView,
    ForecastView,
    GraphStamp,
    ImpactToleranceView,
    MeasuredView,
    RecoveryView,
    SiteData,
    SloView,
)
from recoverable.core.model.slo import SliPoint, SloDefinition
from recoverable.core.slo import evaluate
from recoverable.core.status import Coverage as StatusCoverage
from recoverable.core.status import DependencyState, dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.forecast import CostAtRisk, Duration, FallbackComparison, Forecast, ScenarioDurations
    from recoverable.core.model.record import ExperimentRecord, Record


def _coverage(value: StatusCoverage) -> Coverage:
    return Coverage(passing=value.passing, total=value.total, text=str(value))


def _seconds(value: float) -> str:
    return f"{value:g} s"


def _duration_text(seconds: float, *, lower_bound: bool) -> str:
    return f"at least {_seconds(seconds)}" if lower_bound else _seconds(seconds)


def _recovery(state: DependencyState) -> RecoveryView | None:
    latest = state.latest
    if latest is None:
        return None
    seconds = latest.disruption_duration_s
    return RecoveryView(
        seconds=seconds, lower_bound=latest.aborted, text=_duration_text(round(seconds, 1), lower_bound=latest.aborted)
    )


def _disruption(states: Iterable[DependencyState]) -> DisruptionView | None:
    """The latest Result among the service's Critical Dependencies, ties broken by record id."""
    results = [(s.component, s.latest) for s in states if s.latest is not None]
    if not results:
        return None
    component, latest = max(results, key=lambda item: (item[1].recorded_at, item[1].record_id))
    seconds = latest.disruption_duration_s
    return DisruptionView(
        component=component,
        record_id=latest.record_id,
        recorded_at=latest.recorded_at,
        seconds=seconds,
        lower_bound=latest.aborted,
        text=_duration_text(seconds, lower_bound=latest.aborted),
    )


def _risk(critical: dict[str, tuple[str, ...]], component: str) -> ComponentRisk:
    return ComponentRisk(component=component, business_services=critical.get(component, ()))


def _measured(pair: ScenarioDurations, after: datetime, experiments: Iterable[ExperimentRecord]) -> list[MeasuredView]:
    """The pair's Business Service Result in each Experiment on its Component started strictly after `after`."""
    return [
        MeasuredView(
            record_id=record.record_id,
            started_at=record.body.started_at,
            seconds=result.disruption_duration_s,
            lower_bound=result.aborted,
        )
        for record in experiments
        if record.body.target_component == pair.component and record.body.started_at > after
        for result in record.body.results
        if result.business_service == pair.business_service
    ]


def _cost(cost: CostAtRisk | None) -> ForecastCostView | None:
    if cost is None:
        return None
    return ForecastCostView(
        currency=cost.currency,
        expected=cost.expected,
        worst_case=cost.worst_case,
        services=cost.services,
        services_without_pricing=cost.services_without_pricing,
    )


def _forecasts(records: Iterable[Record], as_of: datetime) -> tuple[ForecastView, ...]:
    """Each Change Forecast Record recorded by `as_of`, matched to later Experiment Records; nothing is re-priced."""
    known = [r for r in records if r.recorded_at <= as_of]
    experiments = sorted((r for r in known if r.kind == "experiment"), key=lambda r: (r.body.started_at, r.record_id))
    forecasts = sorted((r for r in known if r.kind == "forecast"), key=lambda r: (r.body.as_of, r.record_id))
    return tuple(
        ForecastView(
            record_id=record.record_id,
            pr=record.body.pr,
            merge_commit=record.body.merge_commit,
            as_of=record.body.as_of,
            tier=record.body.forecast.tier,
            cost=_cost(record.body.forecast.cost),
            pairs=tuple(
                ForecastPairView(
                    business_service=pair.business_service,
                    component=pair.component,
                    contained=pair.contained,
                    likely=pair.likely,
                    bad=pair.bad,
                    impact_tolerance_s=pair.impact_tolerance_s,
                    beyond_tolerance=pair.beyond_tolerance,
                    measured=tuple(_measured(pair, record.body.as_of, experiments)),
                )
                for pair in record.body.forecast.durations
            ),
        )
        for record in forecasts
    )


def _fallback_side(forecast: Forecast, what_if_record_id: str | None) -> FallbackSideView:
    """One side's view; a duration measured by `what_if_record_id` is labelled `hypothetical`.

    Only a `measured` one: the bad scenario also names the record, for its abort ceiling, and stays `assumed`.
    """
    cost = forecast.cost
    assert cost is not None  # noqa: S101 - the comparison model refuses an unpriced side

    def duration(value: Duration) -> FallbackDuration:
        data = value.model_dump()
        if value.source.record_id == what_if_record_id and value.source.label == "measured":
            data["source"]["label"] = "hypothetical"
        return FallbackDuration.model_validate(data)

    return FallbackSideView(
        tier=forecast.tier,
        expected=cost.expected,
        services=cost.services,
        services_without_pricing=cost.services_without_pricing,
        pairs=tuple(
            FallbackPairView(
                business_service=pair.business_service,
                component=pair.component,
                contained=duration(pair.contained),
                likely=duration(pair.likely),
                bad=duration(pair.bad),
            )
            for pair in forecast.durations
        ),
    )


def _fallback(comparison: FallbackComparison | None) -> FallbackView | None:
    if comparison is None:
        return None
    cost = comparison.without_fallback.cost
    assert cost is not None  # noqa: S101 - the comparison model refuses an unpriced side
    return FallbackView(
        as_of=comparison.as_of,
        what_if_record_id=comparison.what_if_record_id,
        currency=cost.currency,
        without_fallback=_fallback_side(comparison.without_fallback, None),
        with_fallback=_fallback_side(comparison.with_fallback, comparison.what_if_record_id),
        difference=comparison.difference,
    )


def build(
    graph: Graph,
    catalog: CompleteCatalog,
    records: Iterable[Record],
    as_of: datetime,
    *,
    control_map: ControlMap,
    slos: Sequence[SloDefinition] = (),
    points: Iterable[SliPoint] = (),
    fallback: FallbackComparison | None = None,
) -> SiteData:
    """The export for every Business Service in `catalog` and Control in `control_map`; `as_of` is injected."""
    records = tuple(records)
    report = dependency_statuses(graph, records, as_of=as_of)
    catalog.require_dependencies(graph)
    services = []
    for service_id, service in catalog.services.items():
        tolerance = service.impact_tolerance
        services.append(
            BusinessServiceView(
                id=service_id,
                name=service.name,
                coverage=_coverage(report.coverage(service_id)),
                impact_tolerance=ImpactToleranceView(
                    seconds=float(tolerance.seconds),
                    label=tolerance.label,
                    text=_seconds(float(tolerance.seconds)),
                ),
                disruption=_disruption(report.for_service(service_id)),
                dependencies=tuple(
                    DependencyView(
                        component=state.component,
                        status=state.status.value,
                        evidence=None
                        if state.latest is None
                        else Evidence(record_id=state.latest.record_id, recorded_at=state.latest.recorded_at),
                        recovery=_recovery(state),
                    )
                    for state in report.for_service(service_id)
                ),
            )
        )
    framework_of = {c: f.framework_id for f in control_map.frameworks for c in f.allowlist}
    third_party = {c.id for c in graph.components if c.third_party}
    critical = critical_blast_radius(graph)
    return SiteData(
        schema_version=1,
        as_of=as_of,
        graph=GraphStamp(basis=graph.basis, as_of=graph.as_of),
        coverage=_coverage(report.overall),
        business_services=tuple(services),
        concentration_risks=tuple(_risk(critical, c) for c in concentration_risks(graph) if c not in third_party),
        third_party_components=tuple(_risk(critical, c) for c in sorted(third_party)),
        components=tuple(
            ComponentView(
                id=c.id,
                third_party=c.third_party,
                entry_point=c.entry_point,
                blast_radius=blast_radius(graph, c.id),
            )
            for c in sorted(graph.components, key=lambda item: item.id)
        ),
        edges=tuple(EdgeView.model_validate(e.model_dump(by_alias=True)) for e in graph.edges),
        controls=tuple(
            ControlView(
                framework=framework_of[row.control],
                id=row.control,
                status=row.status.value,
                record_ids=row.record_ids,
                latest_recorded_at=row.latest_recorded_at,
            )
            for row in control_statuses(records, control_map=control_map, as_of=as_of)
        ),
        slos=tuple(
            SloView(
                id=status.id,
                name=definition.name,
                target=status.target,
                attainment=status.attainment,
                remaining_budget=status.remaining_budget,
                seeded=status.seeded,
            )
            for definition, status in zip(slos, evaluate(slos, points, as_of), strict=True)
        ),
        forecasts=_forecasts(records, as_of),
        fallback=_fallback(fallback),
    )


def site_data_schema() -> dict[str, object]:
    """The JSON Schema of `site-data.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **SiteData.model_json_schema()}


def to_bytes(data: SiteData) -> bytes:
    """Canonical JSON (AD-5) of the export."""
    return canonical_json_bytes(data.model_dump(mode="json", by_alias=True))
