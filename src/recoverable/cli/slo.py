"""`recoverable slo harvest`: the day's completed check runs become `slo/sli/<day>.jsonl`."""

import argparse
import datetime
import os
from pathlib import Path

from recoverable.adapters.github import GithubError, list_completed_runs
from recoverable.adapters.ledger_store import write_sli_file
from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import load_inputs
from recoverable.core.slo import day_end, freshness_point, harvest_points, points_to_bytes
from recoverable.core.status import dependency_statuses

WORKFLOW = "resilience-check.yml"


def harvest(
    day: datetime.date,
    repo: str | None,
    slos: Path,
    out: Path,
    graph: Path,
    catalog: Path,
    ledger: Path,
) -> None:
    """Write the day's file create-only, with its freshness point; exit 1 with a message, before any API call if the file exists."""
    target = out / f"{day.isoformat()}.jsonl"
    if target.exists():
        raise CommandFailed(target, "already exists; a day is harvested once")
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise CommandFailed(None, "GITHUB_TOKEN is not set; nothing was written")
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise CommandFailed(None, "give --repo or set GITHUB_REPOSITORY; nothing was written")
    inputs = load_inputs(catalog=catalog, graph=graph, ledger=ledger, slos=slos)
    threshold = next((s.threshold_seconds for s in inputs.slos if s.sli == "check-latency"), None)
    if threshold is None:
        raise UnusableInput(slos, "no check-latency SLO with a threshold_seconds")
    freshness = freshness_point(dependency_statuses(inputs.graph, inputs.records, as_of=day_end(day)), day)
    try:
        runs = list_completed_runs(
            repo, WORKFLOW, day, token, os.environ.get("GITHUB_API_URL") or "https://api.github.com"
        )
    except GithubError as exc:
        raise CommandFailed(None, f"could not read the runs of {repo}: {exc}; nothing was written") from None
    data = points_to_bytes((*harvest_points(runs, day, threshold), freshness))
    try:
        path = write_sli_file(out, day, data)
    except OSError as exc:
        raise CommandFailed(target, exc) from exc
    print(f"{path}: {data.count(10)} points written")


def register(commands: flags.Commands) -> None:
    slo = commands.add_parser("slo", help="pipeline SLO commands")
    slo_commands = slo.add_subparsers(dest="slo_command", required=True)
    harvest = slo_commands.add_parser(
        "harvest", help="write slo/sli/DAY.jsonl from the day's completed resilience-check runs"
    )
    harvest.add_argument("--day", required=True, type=flags.day, help="the UTC day, YYYY-MM-DD")
    harvest.add_argument("--repo", help="OWNER/REPO (default: GITHUB_REPOSITORY)")
    flags.add_slos(harvest)
    harvest.add_argument("--out", type=Path, default=flags.SLI, help="output directory (default: slo/sli)")
    flags.add_graph(harvest)
    flags.add_catalog(harvest)
    flags.add_ledger(harvest)
    harvest.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    harvest(args.day, args.repo, args.slos, args.out, args.graph, args.catalog, args.ledger)
