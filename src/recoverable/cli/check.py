"""The Resilience Check wiring: with the plans, the only module besides `cli.discover` that reads Terraform (AD-2, AD-8).

Reads two graphs, or two plans and the observed edges, plus the catalog, the ledger and the Pipeline SLOs; prints the comment, writes nothing; with `--post-to` it also posts it.
"""

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.adapters.conftest import ConftestError, ConftestEvaluator, ConftestMissing
from recoverable.adapters.github import GithubError, upsert_comment
from recoverable.adapters.terraform import read_plan_with_resources
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import load_inputs
from recoverable.core.check import InvalidGraph, TierResultCount, assess
from recoverable.core.graph import EntryPointNotFound
from recoverable.core.graph import build as build_graph
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph, Observed, Snapshot

RUNBOOK_TEMPLATES = Path("templates/runbook")
TIER_DATA = "change-risk-tier.yaml"


def _read[T](plan: Path, read: Callable[[Path], T]) -> T:
    try:
        return read(plan)
    except OSError as exc:
        raise UnusableInput(exc.filename or plan, exc) from exc
    except ValueError as exc:
        raise UnusableInput(plan, exc) from exc


def _plan_graph(
    snapshot: Snapshot, plan: Path, data: Catalog, observed: Observed, as_of: datetime, catalog: Path
) -> Graph:
    try:
        return build_graph(snapshot, "plan", as_of, data.services.values(), observed)
    except EntryPointNotFound as exc:
        raise UnusableInput(catalog, exc) from exc
    except ValueError as exc:
        raise UnusableInput(plan, exc) from exc


def check(
    base_graph: Path | None,
    head_graph: Path | None,
    catalog: Path,
    ledger: Path,
    as_of: datetime,
    base_plan: Path | None = None,
    head_plan: Path | None = None,
    observed: Path | None = None,
    post_to: tuple[str, int] | None = None,
    policies: Path = Path("policies"),
    slos: Path = Path("slo/slos.yaml"),
    sli: Path = Path("slo/sli"),
) -> None:
    """Print the Resilience Check comment; exit 1 naming the path of any unusable input, printing nothing.

    The graphs come from `base_graph` and `head_graph`, or from `base_plan` and `head_plan` with the
    `observed` edges of the base commit; both use `as_of`. With `post_to` (repository, pull request number) the comment is
    also posted with `GITHUB_TOKEN` at `GITHUB_API_URL`; a missing token exits 1 before anything is read, and a failed post exits 1 after the comment is printed. A gating Policy Finding also exits 1, after printing and posting. A missing `ledger` means every Dependency is Untested.
    The Pipeline SLOs in `slos` are evaluated over the points in `sli` (a missing directory has none); an exhausted budget
    adds the advisory Error budget section and never changes the exit code.
    The `change-risk-tier` data comes from `policies` (the base checkout in CI); with it and a planned change to a
    Component, the comment ends with the advisory Change Cost Forecast section. Policies that give other than one
    tier result with that data exit 1 naming `policies`.
    """
    token = os.environ.get("GITHUB_TOKEN") or ""
    if post_to is not None and not token:
        raise CommandFailed(None, "GITHUB_TOKEN is not set; nothing was posted")
    if base_plan is None:
        if base_graph is None or head_graph is None:
            raise TypeError("check: needs base_graph and head_graph, or base_plan, head_plan and observed")
        graphs = load_inputs(incomplete_catalog=catalog, graph=head_graph, base_graph=base_graph)
        data, base, head, resources = graphs.incomplete_catalog, graphs.base_graph, graphs.graph, []
        base_values, head_values = {}, {}
    else:
        if head_plan is None or observed is None:
            raise TypeError("check: base_plan needs head_plan and observed")
        data = load_inputs(incomplete_catalog=catalog).incomplete_catalog
        try:
            edges = Observed.model_validate_json(observed.read_bytes())
        except (OSError, ValueError) as exc:
            raise UnusableInput(observed, exc) from exc
        base_snapshot, _, base_values = _read(base_plan, read_plan_with_resources)
        base = _plan_graph(base_snapshot, base_plan, data, edges, as_of, catalog)
        head_snapshot, resources, head_values = _read(head_plan, read_plan_with_resources)
        head = _plan_graph(head_snapshot, head_plan, data, edges, as_of, catalog)
        base_graph, head_graph = base_plan, head_plan
    inputs = load_inputs(
        ledger=ledger, slos=slos, sli=sli, runbook_templates=RUNBOOK_TEMPLATES, tier_data=policies / TIER_DATA
    )
    try:
        assessment = assess(
            base,
            head,
            data,
            ConftestEvaluator(policies),
            as_of=as_of,
            templates=inputs.runbook_templates,
            records=inputs.records,
            slos=inputs.slos,
            points=inputs.sli_points,
            planned_resources=resources,
            base_planned=base_values,
            head_planned=head_values,
            tier_data=inputs.tier_data,
        )
    except InvalidGraph as exc:
        raise UnusableInput(base_graph if exc.side == "base" else head_graph, exc) from exc
    except TierResultCount as exc:
        raise CommandFailed(policies, exc) from exc
    except ConftestError as exc:
        raise CommandFailed("conftest" if isinstance(exc, ConftestMissing) else policies, exc) from exc
    except TemplateError as exc:
        raise UnusableInput(RUNBOOK_TEMPLATES, exc) from exc
    print(assessment.comment, end="")
    if post_to is not None:
        repo, number = post_to
        try:
            upsert_comment(
                repo, number, assessment.comment, token, os.environ.get("GITHUB_API_URL") or "https://api.github.com"
            )
        except GithubError as exc:
            raise CommandFailed(None, f"could not post the comment to {repo}#{number}: {exc}") from None
    if assessment.gates:
        raise SystemExit(1)
