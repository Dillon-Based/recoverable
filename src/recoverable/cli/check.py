"""The Resilience Check wiring: with the plans, the only module besides `cli.discover` that reads Terraform (AD-2, AD-8).

Reads two graphs, or two plans and the observed edges, plus the catalog, the ledger and the Pipeline SLOs; prints the comment, writes nothing; with `--post-to` it also posts it.
"""

import argparse
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.adapters.conftest import ConftestError, ConftestEvaluator, ConftestMissing
from recoverable.adapters.github import GithubError, upsert_comment
from recoverable.adapters.terraform import read_plan_with_resources
from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import load_inputs
from recoverable.core.check import InvalidGraph, TierResultCount, assess
from recoverable.core.graph import EntryPointNotFound
from recoverable.core.graph import build as build_graph
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph, Observed, Snapshot

RUNBOOK_TEMPLATES = flags.RUNBOOK_TEMPLATES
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


@dataclass(frozen=True)
class Graphs:
    """A change given as the graph files before and after it."""

    base: Path
    head: Path


@dataclass(frozen=True)
class Plans:
    """A change given as the base and head plans, with the observed edges of the base commit."""

    base: Path
    head: Path
    observed: Path


def check(
    change: Graphs | Plans,
    catalog: Path,
    ledger: Path,
    as_of: datetime,
    post_to: tuple[str, int] | None,
    policies: Path,
    slos: Path,
    sli: Path,
    cost_model: Path,
) -> None:
    """Print the Resilience Check comment; exit 1 naming the path of any unusable input, printing nothing.

    The graphs come from the `change`'s graph files, or are built from its plans and observed edges; both use `as_of`. With `post_to` (repository, pull request number) the comment is
    also posted with `GITHUB_TOKEN` at `GITHUB_API_URL`; a missing token exits 1 before anything is read, and a failed post exits 1 after the comment is printed. A gating Policy Finding also exits 1, after printing and posting. A missing `ledger` means every Dependency is Untested.
    The Pipeline SLOs in `slos` are evaluated over the points in `sli` (a missing directory has none); an exhausted budget
    adds the advisory Error budget section and never changes the exit code.
    The `change-risk-tier` data comes from `policies` (the base checkout in CI); with it and a planned change to a
    Component, the comment ends with the advisory Change Cost Forecast section. Policies that give other than one
    tier result with that data exit 1 naming `policies`. With `cost_model` (the base checkout's in CI) the section also
    gives each Failure Scenario duration and its source; a missing file gives the tier alone, an unusable one exits 1
    naming it.
    """
    token = os.environ.get("GITHUB_TOKEN") or ""
    if post_to is not None and not token:
        raise CommandFailed(None, "GITHUB_TOKEN is not set; nothing was posted")
    if isinstance(change, Graphs):
        graphs = load_inputs(incomplete_catalog=catalog, graph=change.head, base_graph=change.base)
        data, base, head, resources = graphs.incomplete_catalog, graphs.base_graph, graphs.graph, []
        base_values, head_values = {}, {}
    else:
        data = load_inputs(incomplete_catalog=catalog).incomplete_catalog
        try:
            edges = Observed.model_validate_json(change.observed.read_bytes())
        except (OSError, ValueError) as exc:
            raise UnusableInput(change.observed, exc) from exc
        base_snapshot, _, base_values = _read(change.base, read_plan_with_resources)
        base = _plan_graph(base_snapshot, change.base, data, edges, as_of, catalog)
        head_snapshot, resources, head_values = _read(change.head, read_plan_with_resources)
        head = _plan_graph(head_snapshot, change.head, data, edges, as_of, catalog)
    inputs = load_inputs(
        ledger=ledger,
        slos=slos,
        sli=sli,
        runbook_templates=RUNBOOK_TEMPLATES,
        tier_data=policies / TIER_DATA,
        cost_model=cost_model,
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
            cost_model=inputs.cost_model,
        )
    except InvalidGraph as exc:
        raise UnusableInput(change.base if exc.side == "base" else change.head, exc) from exc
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


def register(commands: flags.Commands) -> None:
    check = commands.add_parser(
        "check", help="print the Resilience Check comment for a change from a base to a head graph"
    )
    check.add_argument("--base-graph", type=Path, help="graph.json before the change")
    check.add_argument("--head-graph", type=Path, help="graph.json with the change")
    check.add_argument(
        "--base-plan",
        type=Path,
        help="`terraform show -json` of the base plan (empty state, no refresh), instead of --base-graph",
    )
    check.add_argument(
        "--head-plan", type=Path, help="`terraform show -json` of the head plan, instead of --head-graph"
    )
    check.add_argument("--observed", type=Path, help="observed.json of the base commit; needed with the plans")
    flags.add_catalog(check)
    flags.add_ledger(check)
    check.add_argument(
        "--policies",
        type=Path,
        default=Path("policies"),
        help="directory of Rego Policies run with Conftest (default: policies)",
    )
    flags.add_slos(check)
    flags.add_sli(check)
    flags.add_cost_model(check)
    flags.add_as_of(check, required=True)
    check.add_argument(
        "--post-to",
        type=flags.pull_request,
        metavar="OWNER/REPO#N",
        help="also create or update the one comment on this pull request; needs GITHUB_TOKEN (API root: GITHUB_API_URL)",
    )
    check.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if (args.base_graph is None) != (args.head_graph is None) or (args.base_plan is None) != (args.head_plan is None):
        parser.error("give both --base-graph and --head-graph, or both --base-plan and --head-plan")
    if (args.base_graph is None) == (args.base_plan is None):
        parser.error("give the graphs or the plans, one pair only")
    if args.base_plan is not None and args.observed is None:
        parser.error("--base-plan and --head-plan need --observed")
    if args.base_plan is None and args.observed is not None:
        parser.error("--observed needs --base-plan and --head-plan")
    change = (
        Graphs(args.base_graph, args.head_graph)
        if args.base_plan is None
        else Plans(args.base_plan, args.head_plan, args.observed)
    )
    check(
        change,
        args.catalog,
        args.ledger,
        args.as_of,
        args.post_to,
        args.policies,
        slos=args.slos,
        sli=args.sli,
        cost_model=args.cost_model,
    )
