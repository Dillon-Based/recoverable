"""Pure text of the Resilience Check comment (AD-1): graphs, catalog, templates, records, SLOs and `as_of` in."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from recoverable.core.graph import concentration_risks
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph
from recoverable.core.runbook import diff
from recoverable.core.slo import evaluate
from recoverable.core.status import DependencyStatus, dependency_statuses

if TYPE_CHECKING:
    from recoverable.core.model.record import Record
    from recoverable.core.model.slo import SliPoint, SloDefinition
    from recoverable.core.policy_input import PolicyFinding

MARKER = "<!-- recoverable:resilience-check -->"
GATING = "gating"
NO_CHANGE = "No change to the resilience of any Business Service."
POLICY_URL = "https://github.com/Dillon-Based/recoverable/blob/main/docs/error-budget-policy.md"

Section = tuple[str, str]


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
    lines = []
    for component in new:
        services = sorted({d.business_service for d in head.dependencies if d.critical and d.component == component})
        lines.append(f"- `{component}`: " + ", ".join(f"`{s}`" for s in services))
    return ("Concentration Risks", "\n".join(lines)) if lines else None


def gating(findings: Iterable[PolicyFinding]) -> bool:
    """Whether any Policy Finding is gating: it adds the comment's failed line and fails the check."""
    return any(f.severity == GATING for f in findings)


def _policy_findings(findings: Iterable[PolicyFinding]) -> Section | None:
    findings = tuple(findings)
    lines = [
        f"- {'**GATING** ' if f.severity == GATING else ''}`{f.policy_id}` ({f.severity}): {f.message}"
        for f in findings
    ]
    if gating(findings):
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


def build(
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
) -> str:
    """The comment, starting with `MARKER`; sections with nothing to say are left out.

    The Error budget section says nothing about Business Service resilience, so when it is the only
    section the no-change line still comes first.
    """
    records = tuple(records)
    candidates = (
        _runbook_diffs(base, head, catalog, templates, as_of, records),
        _untested(head, as_of, records),
        _concentration(base, head),
        _policy_findings(findings),
    )
    sections = [section for section in candidates if section is not None]
    budget = _error_budget(slos, points, as_of)
    if budget is not None:
        sections.append(budget)
    if not sections:
        return f"{MARKER}\n{NO_CHANGE}\n"
    body = "\n\n".join(f"## {title}\n\n{text}" for title, text in sections)
    lead = f"{NO_CHANGE}\n\n" if sections == [budget] else "\n"
    return f"{MARKER}\n{lead}{body}\n"
