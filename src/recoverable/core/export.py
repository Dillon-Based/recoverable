"""The `site-data.json` export (AD-10): Coverage and Dependency Status for the report and the dashboard."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING

from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.model.graph import Graph
from recoverable.core.model.site_data import (
    BusinessServiceView,
    Coverage,
    DependencyView,
    Evidence,
    GraphStamp,
    SiteData,
)
from recoverable.core.status import Coverage as StatusCoverage
from recoverable.core.status import dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.record import Record


class MissingDependencies(ValueError):
    """The catalog names a Business Service the graph has no Dependencies for."""


def _coverage(value: StatusCoverage) -> Coverage:
    return Coverage(passing=value.passing, total=value.total, text=str(value))


def build(graph: Graph, catalog: dict, records: Iterable[Record], as_of: datetime) -> SiteData:
    """The export for every Business Service in the validated `catalog`; `as_of` is injected."""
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
    return SiteData(
        schema_version=1,
        as_of=as_of,
        graph=GraphStamp(basis=graph.basis, as_of=graph.as_of),
        coverage=_coverage(report.overall),
        business_services=tuple(services),
    )


def site_data_schema() -> dict[str, object]:
    """The JSON Schema of `site-data.json`."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **SiteData.model_json_schema()}


def to_bytes(data: SiteData) -> bytes:
    """Canonical JSON (AD-5) of the export."""
    return canonical_json_bytes(data.model_dump(mode="json"))
