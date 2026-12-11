"""The `site-data.json` export (AD-10): Coverage and Dependency Status for the report and the dashboard."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.canonical import canonical_json_bytes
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
    GraphStamp,
    ImpactToleranceView,
    SiteData,
    SloView,
)
from recoverable.core.evidence import control_statuses
from recoverable.core.graph import blast_radius, concentration_risks
from recoverable.core.model.slo import SliPoint, SloDefinition
from recoverable.core.slo import evaluate
from recoverable.core.status import Coverage as StatusCoverage
from recoverable.core.status import DependencyState, dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.record import Record


class MissingDependencies(ValueError):
    """The catalog names a Business Service the graph has no Dependencies for."""


def _coverage(value: StatusCoverage) -> Coverage:
    return Coverage(passing=value.passing, total=value.total, text=str(value))


def _seconds(value: float) -> str:
    return f"{value:g} s"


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
        text=f"at least {_seconds(seconds)}" if latest.aborted else _seconds(seconds),
    )


def _risk(graph: Graph, component: str) -> ComponentRisk:
    services = sorted({d.business_service for d in graph.dependencies if d.component == component and d.critical})
    return ComponentRisk(component=component, business_services=tuple(services))


def build(
    graph: Graph,
    catalog: dict,
    records: Iterable[Record],
    as_of: datetime,
    *,
    control_map: ControlMap,
    slos: Sequence[SloDefinition] = (),
    points: Iterable[SliPoint] = (),
) -> SiteData:
    """The export for every Business Service in the validated `catalog` and Control in `control_map`; `as_of` is injected."""
    records = tuple(records)
    report = dependency_statuses(graph, records, as_of=as_of)
    with_dependencies = {d.business_service for d in graph.dependencies}
    services = []
    for service_id in sorted(catalog["services"]):
        if service_id not in with_dependencies:
            raise MissingDependencies(
                f"Business Service {service_id!r} has no Dependencies in the graph; it predates the catalog"
            )
        services.append(
            BusinessServiceView(
                id=service_id,
                name=catalog["services"][service_id]["name"],
                coverage=_coverage(report.coverage(service_id)),
                impact_tolerance=ImpactToleranceView(
                    seconds=float(catalog["services"][service_id]["impact_tolerance"]["seconds"]),
                    label=catalog["services"][service_id]["impact_tolerance"]["label"],
                    text=_seconds(float(catalog["services"][service_id]["impact_tolerance"]["seconds"])),
                ),
                disruption=_disruption(report.for_service(service_id)),
                dependencies=tuple(
                    DependencyView(
                        component=state.component,
                        status=state.status.value,
                        evidence=None
                        if state.latest is None
                        else Evidence(record_id=state.latest.record_id, recorded_at=state.latest.recorded_at),
                    )
                    for state in report.for_service(service_id)
                ),
            )
        )
    framework_of = {c: f.framework_id for f in control_map.frameworks for c in f.allowlist}
    third_party = {c.id for c in graph.components if c.third_party}
    return SiteData(
        schema_version=1,
        as_of=as_of,
        graph=GraphStamp(basis=graph.basis, as_of=graph.as_of),
        coverage=_coverage(report.overall),
        business_services=tuple(services),
        concentration_risks=tuple(
            _risk(graph, c) for c in concentration_risks(graph) if c not in third_party
        ),
        third_party_components=tuple(_risk(graph, c) for c in sorted(third_party)),
        components=tuple(
            ComponentView(
                id=c.id,
                third_party=c.third_party,
                entry_point=c.entry_point,
                blast_radius=blast_radius(graph, c.id),
            )
            for c in sorted(graph.components, key=lambda item: item.id)
        ),
        edges=tuple(
            EdgeView.model_validate(e.model_dump(by_alias=True)) for e in graph.edges
        ),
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
    )


def site_data_schema() -> dict[str, object]:
    """The JSON Schema of `site-data.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **SiteData.model_json_schema()}


def to_bytes(data: SiteData) -> bytes:
    """Canonical JSON (AD-5) of the export."""
    return canonical_json_bytes(data.model_dump(mode="json", by_alias=True))
