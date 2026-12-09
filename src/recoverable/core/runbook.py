"""Pure rendering of one Runbook per Business Service (AD-1, AD-5)."""

from datetime import datetime

from jinja2 import DictLoader, Environment, StrictUndefined

from recoverable.core.model.graph import Graph

TEMPLATE = "runbook.md.j2"


class MissingDependencies(ValueError):
    """The catalog names a Business Service the graph has no Dependencies for."""


def _utc(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def render(graph: Graph, catalog: dict, templates: dict[str, str], as_of: datetime) -> dict[str, str]:
    """Business Service id to its Runbook Markdown, for every service in the validated `catalog`."""
    env = Environment(
        loader=DictLoader(templates),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
    )
    template = env.get_template(TEMPLATE)
    rows: dict[str, list] = {}
    for dependency in graph.dependencies:
        rows.setdefault(dependency.business_service, []).append(dependency)
    graph_view = {"basis": graph.basis, "as_of": _utc(graph.as_of)}
    runbooks: dict[str, str] = {}
    for service_id in sorted(catalog["services"]):
        if service_id not in rows:
            raise MissingDependencies(
                f"Business Service {service_id!r} has no Dependencies in the graph; it predates the catalog"
            )
        service = catalog["services"][service_id]
        critical = sorted((d for d in rows[service_id] if d.critical), key=lambda d: d.component)
        runbooks[service_id] = template.render(
            service={
                "id": service_id,
                "name": service["name"],
                "impact_tolerance": service["impact_tolerance"],
            },
            graph=graph_view,
            as_of=_utc(as_of),
            dependencies=critical,
        )
    return runbooks
