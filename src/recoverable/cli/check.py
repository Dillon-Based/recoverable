"""The Resilience Check wiring: with the plans, the only module besides `cli.discover` that reads Terraform (AD-2, AD-8).

Reads two graphs, or two plans, plus the head catalog, and from the base checkout the inputs that judge the change
(`cli.inputs.FORECAST_INPUT_SET`); prints the comment, writes nothing; with `--post-to` it also posts it.
"""

import argparse
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.adapters.conftest import ConftestError, ConftestEvaluator, ConftestMissing
from recoverable.adapters.github import GithubError, list_labels, upsert_comment
from recoverable.adapters.terraform import read_plan_with_resources
from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import OBSERVED, Inputs, load_inputs
from recoverable.core.check import InvalidGraph, TierResultCount, assess
from recoverable.core.graph import EntryPointNotFound
from recoverable.core.graph import build as build_graph
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph, Observed, Snapshot
from recoverable.core.policy_input import PlannedValues

RUNBOOK_TEMPLATES = flags.RUNBOOK_TEMPLATES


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
    """A change given as the base and head plans; their graphs take the base commit's observed edges."""

    base: Path
    head: Path


@dataclass(frozen=True)
class ReadChange:
    """A change as `check` and `forecast` judge it: the loaded inputs, both graphs and the head plan's resources."""

    inputs: Inputs
    base_graph: Graph
    head_graph: Graph
    resources: list[dict]
    base_values: PlannedValues
    head_values: PlannedValues


def read_change(
    change: Graphs | Plans,
    catalog: Path,
    base: Path,
    as_of: datetime,
    runbook_templates: Path | None = None,
) -> ReadChange:
    """Load the inputs from `base` (and the head `catalog`) and the change's graphs; exit 1 naming any unusable path.

    `runbook_templates` is read only when given.
    """
    if isinstance(change, Graphs):
        inputs = load_inputs(
            incomplete_catalog=catalog,
            graph=change.head,
            base_graph=change.base,
            runbook_templates=runbook_templates,
            base=base,
        )
        return ReadChange(inputs, inputs.base_graph, inputs.graph, [], {}, {})
    inputs = load_inputs(incomplete_catalog=catalog, runbook_templates=runbook_templates, base=base)
    data = inputs.incomplete_catalog
    edges = inputs.observed
    if edges is None:
        raise UnusableInput(base / OBSERVED, "No such file or directory")
    base_snapshot, _, base_values = _read(change.base, read_plan_with_resources)
    base_graph = _plan_graph(base_snapshot, change.base, data, edges, as_of, catalog)
    head_snapshot, resources, head_values = _read(change.head, read_plan_with_resources)
    head_graph = _plan_graph(head_snapshot, change.head, data, edges, as_of, catalog)
    return ReadChange(inputs, base_graph, head_graph, resources, base_values, head_values)


@contextmanager
def judging(change: Graphs | Plans, policies: Path) -> Generator[None]:
    """Turn what judging the change can raise into the command's failures, naming the path at fault."""
    try:
        yield
    except InvalidGraph as exc:
        raise UnusableInput(change.base if exc.side == "base" else change.head, exc) from exc
    except TierResultCount as exc:
        raise CommandFailed(policies, exc) from exc
    except ConftestError as exc:
        raise CommandFailed("conftest" if isinstance(exc, ConftestMissing) else policies, exc) from exc
    except TemplateError as exc:
        raise UnusableInput(RUNBOOK_TEMPLATES, exc) from exc


def check(change: Graphs | Plans, catalog: Path, base: Path, as_of: datetime, post_to: tuple[str, int] | None) -> None:
    """Print the Resilience Check comment; exit 1 naming the path of any unusable input, printing nothing.

    The graphs come from the `change`'s graph files, or are built from its plans and the base's observed edges; both
    use `as_of`. With `post_to` (repository, pull request number) the comment is
    also posted with `GITHUB_TOKEN` at `GITHUB_API_URL`; a missing token exits 1 before anything is read, and a failed post exits 1 after the comment is printed. A gating Policy Finding also exits 1, after printing and posting.

    `catalog` is the head's Catalog, which the sections about the change read. Everything that judges the change
    comes from `base`, the base checkout in CI (`cli.inputs.FORECAST_INPUT_SET`). A missing Evidence Ledger means
    every Dependency is Untested. The Pipeline SLOs are evaluated over the SLI points (a missing directory has none);
    an exhausted budget adds the advisory Error budget section and never changes the exit code. A missing or unusable
    base `services.yaml` or SLO file exits 1 naming it, and so do missing `state/observed.json` with plans.
    With the `change-risk-tier` data in the Policies and a planned change to a Component, the comment ends with the
    advisory Change Cost Forecast section. Policies that give other than one tier result with that data exit 1 naming
    their directory. With a cost model the section also gives each Failure Scenario duration and its source, the
    minutes beyond each base Impact Tolerance and the unpriced flags; a missing file gives the tier alone, an unusable
    one exits 1 naming it.

    With `post_to` the pull request's labels are read from the API before anything else is printed; a failed read
    exits 1 naming the pull request. The tier-control Policies compare them with the controls the Change Risk Tier
    expects (tier data `controls`) and give an advisory finding for each label missing. Without `post_to` there is no
    pull request, so there are no labels and every expected control is reported missing. Labels never move the tier
    or the forecast.
    """
    token = os.environ.get("GITHUB_TOKEN") or ""
    api_url = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
    if post_to is not None and not token:
        raise CommandFailed(None, "GITHUB_TOKEN is not set; nothing was posted")
    labels: tuple[str, ...] = ()
    if post_to is not None:
        repo, number = post_to
        try:
            labels = list_labels(repo, number, token, api_url)
        except GithubError as exc:
            raise CommandFailed(None, f"could not read the labels of {repo}#{number}: {exc}") from None
    read = read_change(change, catalog, base, as_of, RUNBOOK_TEMPLATES)
    inputs = read.inputs
    policies = inputs.policies
    with judging(change, policies):
        assessment = assess(
            read.base_graph,
            read.head_graph,
            inputs.incomplete_catalog,
            ConftestEvaluator(policies),
            as_of=as_of,
            templates=inputs.runbook_templates,
            records=inputs.records,
            slos=inputs.slos,
            points=inputs.sli_points,
            planned_resources=read.resources,
            base_planned=read.base_values,
            head_planned=read.head_values,
            tier_data=inputs.tier_data,
            cost_model=inputs.cost_model,
            base_catalog=inputs.base_catalog,
            labels=labels,
        )
    print(assessment.comment, end="")
    if post_to is not None:
        repo, number = post_to
        try:
            upsert_comment(repo, number, assessment.comment, token, api_url)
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
    flags.add_catalog(check)
    flags.add_base(check)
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
    change = (
        Graphs(args.base_graph, args.head_graph) if args.base_plan is None else Plans(args.base_plan, args.head_plan)
    )
    check(change, args.catalog, args.base, args.as_of, args.post_to)
