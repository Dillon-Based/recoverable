"""`recoverable forecast`: one merge commit becomes one Change Forecast Record, or nothing (AD-8).

The pull request is found through the GitHub API; its change is read from the base and head plans exactly as
`recoverable check` reads it, and judged by the same `core.check.score`.
"""

import argparse
import os
from datetime import datetime
from pathlib import Path

from recoverable.adapters.clock import SystemClock
from recoverable.adapters.conftest import ConftestEvaluator
from recoverable.adapters.git_blobs import input_versions
from recoverable.adapters.github import (
    GithubError,
    first_parent,
    list_completed_runs,
    list_labels,
    merged_pull_request,
    pull_request_numbers,
)
from recoverable.adapters.ledger_store import mint_ulid, write_record
from recoverable.cli import flags
from recoverable.cli.check import Plans, judging, read_change
from recoverable.cli.errors import CommandFailed
from recoverable.cli.inputs import FORECAST_INPUT_SET, load_inputs
from recoverable.cli.slo import WORKFLOW
from recoverable.core.check import score
from recoverable.core.evidence import build_forecast_record


def forecast(
    merge_commit: str,
    repo: str | None,
    plans: Plans,
    catalog: Path,
    base: Path,
    controls: Path,
    ledger_out: Path,
    as_of: datetime,
) -> None:
    """Write one Change Forecast Record for the pull request `merge_commit` merged, or write nothing and say why.

    Nothing is written, and the exit is 0, when the commit is not the merge commit of a pull request, when it is
    one commit of a rebase merge (a `::warning::` names it), or when the change has no Forecast. A missing token or
    repository, an API failure and any unusable input exit 1 naming the cause, with nothing written. The Forecast is
    the one `check` gives for the same plans and `base`; `as_of` stamps it; `checked_head` is the head of the latest
    completed Resilience Check run of the pull request, or null.
    """
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise CommandFailed(None, "GITHUB_TOKEN is not set; nothing was written")
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise CommandFailed(None, "give --repo or set GITHUB_REPOSITORY; nothing was written")
    api_url = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
    try:
        pull = merged_pull_request(repo, merge_commit, token, api_url)
        if pull is None:
            print(f"{merge_commit} is not the merge commit of a pull request in {repo}; nothing was written")
            return
        parent = first_parent(repo, merge_commit, token, api_url)
        if pull.number in pull_request_numbers(repo, parent, token, api_url):
            print(
                f"::warning::{merge_commit} is one of several commits {repo}#{pull.number} merged by rebase; "
                "nothing was written"
            )
            return
        labels = list_labels(repo, pull.number, token, api_url)
        runs = list_completed_runs(repo, WORKFLOW, None, token, api_url, branch=pull.head_ref, pull_request=pull.number)
    except GithubError as exc:
        raise CommandFailed(None, f"could not read {repo} from the API: {exc}; nothing was written") from None
    latest = max(runs, key=lambda run: run.updated_at, default=None)
    checked_head = None if latest is None else latest.head_sha

    read = read_change(plans, catalog, base, as_of)
    inputs = read.inputs
    with judging(plans, inputs.policies):
        scored = score(
            read.base_graph,
            read.head_graph,
            inputs.incomplete_catalog,
            ConftestEvaluator(inputs.policies),
            as_of=as_of,
            records=inputs.records,
            planned_resources=read.resources,
            base_planned=read.base_values,
            head_planned=read.head_values,
            tier_data=inputs.tier_data,
            cost_model=inputs.cost_model,
            base_catalog=inputs.base_catalog,
            labels=labels,
        )
    if scored.forecast is None:
        print(f"{repo}#{pull.number} has no Forecast; nothing was written")
        return
    control_map = load_inputs(controls=controls).control_map
    try:
        record = build_forecast_record(
            pr=pull.number,
            base_commit=parent,
            merge_commit=merge_commit,
            checked_head=checked_head,
            as_of=as_of,
            labels=labels,
            input_versions=input_versions(base, FORECAST_INPUT_SET),
            forecast=scored.forecast,
            record_id=mint_ulid(),
            run_id=mint_ulid(),
            recorded_at=SystemClock().now(),
            control_map=control_map,
        )
        written = write_record(ledger_out, record)
    except (OSError, ValueError) as exc:
        raise CommandFailed(ledger_out, exc) from exc
    print(f"{written}: Change Forecast Record for {repo}#{pull.number}, Controls: {', '.join(record.controls)}")


def register(commands: flags.Commands) -> None:
    command = commands.add_parser(
        "forecast", help="write the Change Forecast Record of the pull request a merge commit merged"
    )
    command.add_argument("--merge-commit", required=True, help="the merge commit on the base branch")
    command.add_argument("--repo", help="OWNER/REPO (default: GITHUB_REPOSITORY)")
    command.add_argument("--base-plan", type=Path, required=True, help="`terraform show -json` of the base plan")
    command.add_argument("--head-plan", type=Path, required=True, help="`terraform show -json` of the head plan")
    flags.add_catalog(command)
    flags.add_base(command)
    flags.add_controls(command)
    command.add_argument(
        "--ledger-out",
        type=Path,
        default=flags.LEDGER,
        help="Evidence Ledger directory to write to (default: evidence/ledger)",
    )
    flags.add_as_of(command, required=True)
    command.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    forecast(
        args.merge_commit,
        args.repo,
        Plans(args.base_plan, args.head_plan),
        args.catalog,
        args.base,
        args.controls,
        args.ledger_out,
        args.as_of,
    )
