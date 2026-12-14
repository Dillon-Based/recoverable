"""Pure rendering of one Runbook per Business Service (AD-1, AD-5)."""

from __future__ import annotations

import difflib
from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING

from jinja2 import DictLoader, Environment, StrictUndefined

from recoverable.core.model.graph import Graph
from recoverable.core.status import DependencyState, dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.record import Record

TEMPLATE = "runbook.md.j2"
RECOVERY_DIR = "recovery"
GENERIC_RECOVERY = f"{RECOVERY_DIR}/generic.md.j2"


class MissingDependencies(ValueError):
    """The catalog names a Business Service the graph has no Dependencies for."""


def _utc(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _tested(state: DependencyState, recovery: str) -> dict:
    """The template's view of one Critical Dependency: no object it could format differently."""
    latest = state.latest
    return {
        "component": state.component,
        "status": state.status.value,
        "recovery": recovery,
        "latest": None
        if latest is None
        else {
            "date": latest.recorded_at.strftime("%Y-%m-%d"),
            "duration": f"{latest.disruption_duration_s:.1f} s",
            "record_id": latest.record_id,
            "aborted": latest.aborted,
        },
    }


def _recovery(env: Environment, templates: dict[str, str], component: str) -> str:
    """The Component's own recovery steps, or the generic ones when it has no template."""
    name = f"{RECOVERY_DIR}/{component}.md.j2"
    if name not in templates:
        name = GENERIC_RECOVERY
    return env.get_template(name).render(component=component).rstrip("\n")


def render(
    graph: Graph,
    catalog: dict,
    templates: dict[str, str],
    as_of: datetime,
    records: Iterable[Record] = (),
) -> dict[str, str]:
    """Business Service id to its Runbook Markdown, for every service in the validated `catalog`.

    `records` is the Evidence Ledger; with none, every Critical Dependency is Untested.
    """
    report = dependency_statuses(graph, records, as_of=as_of)
    env = Environment(
        loader=DictLoader(templates),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,  # noqa: S701 - Runbooks are Markdown, not HTML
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
        states = report.for_service(service_id)
        runbooks[service_id] = template.render(
            service={
                "id": service_id,
                "name": service["name"],
                "impact_tolerance": service.get("impact_tolerance"),
            },
            graph=graph_view,
            as_of=_utc(as_of),
            dependencies=[_tested(state, _recovery(env, templates, state.component)) for state in states],
            coverage=str(report.coverage(service_id)),
        )
    return runbooks


def diff(
    base: Graph,
    proposed: Graph,
    catalog: dict,
    templates: dict[str, str],
    as_of: datetime,
    records: Iterable[Record] = (),
) -> dict[str, str]:
    """Business Service id to the unified diff of its Runbook from `base` to `proposed`.

    Both sides use the same catalog, templates, ledger and `as_of`, and the proposed graph is
    stamped with the base graph's own `basis` and `as_of`, so only Dependencies show as changes.
    A Business Service whose Runbook is unchanged is left out.
    """
    records = tuple(records)
    proposed = proposed.model_copy(update={"basis": base.basis, "as_of": base.as_of})
    before = render(base, catalog, templates, as_of, records)
    after = render(proposed, catalog, templates, as_of, records)
    diffs: dict[str, str] = {}
    for service_id in sorted(before):
        if before[service_id] == after[service_id]:
            continue
        diffs[service_id] = "".join(
            difflib.unified_diff(
                before[service_id].splitlines(keepends=True),
                after[service_id].splitlines(keepends=True),
                fromfile=f"base/{service_id}.md",
                tofile=f"proposed/{service_id}.md",
            )
        )
    return diffs
