"""`recoverable forecast`: one merge commit becomes one Change Forecast Record, or nothing (AD-8).

The pull request is found through the GitHub API; its change is read from the base and head plans exactly as
`recoverable check` reads it, and judged by the same `core.check.score`. A merge is recorded when a `forecast`
record on `origin/main` names it (AD-13): `forecast pending` lists the merges that are not, and `forecast` asks
again, after fetching, before it writes.

`forecast --what-if` records nothing and calls no API: it scores one committed pair of plans with and without a
hypothetical Experiment Record, and writes the comparison beside it.
"""

import argparse
import os
from datetime import datetime
from pathlib import Path

from recoverable.adapters.clock import SystemClock
from recoverable.adapters.conftest import ConftestEvaluator
from recoverable.adapters.errors import InputFileError
from recoverable.adapters.git_blobs import input_versions
from recoverable.adapters.git_history import (
    GitHistoryError,
    fetch_main,
    files_at_origin_main,
    first_parent_since_added,
)
from recoverable.adapters.github import (
    GithubError,
    first_parent,
    list_completed_runs,
    list_labels,
    merged_pull_request,
    pull_request_commits,
    pull_request_numbers,
)
from recoverable.adapters.ledger_store import load_what_if, mint_ulid, parse_records, write_record
from recoverable.cli import flags
from recoverable.cli.check import Plans, judging, read_change
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import FORECAST_INPUT_SET, load_inputs
from recoverable.cli.slo import WORKFLOW
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.check import compare, score
from recoverable.core.evidence import build_forecast_record

FORECAST_WORKFLOW = ".github/workflows/forecast.yml"  # merges older than the commit that added it need no record
WHAT_IF = Path("what-if")
WHAT_IF_COMPARISON = flags.FALLBACK.name


def recorded_merges(checkout: Path) -> set[str]:
    """The merge commit of every `forecast` record in the Evidence Ledger on `origin/main`.

    Read from the commit, so neither the working tree nor a file's name counts.
    """
    files = files_at_origin_main(checkout, flags.LEDGER.as_posix())
    records = parse_records((Path(f"origin/main:{path}"), data) for path, data in files if path.endswith(".jsonl"))
    return {record.body.merge_commit for record in records if record.kind == "forecast"}


def _api_access(repo: str | None, outcome: str) -> tuple[str, str, str]:
    """The token, repository and API root; `outcome` ends the message when one is missing."""
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise CommandFailed(None, f"GITHUB_TOKEN is not set; {outcome}")
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise CommandFailed(None, f"give --repo or set GITHUB_REPOSITORY; {outcome}")
    return token, repo, os.environ.get("GITHUB_API_URL") or "https://api.github.com"


def pending(repo: str | None, checkout: Path) -> None:
    """Print the full SHA of each pull request merge on `origin/main` that has no record yet, oldest first.

    The walk is first-parent, from the commit that added the forecast workflow. Nothing is fetched or written,
    and nothing is printed unless every commit could be judged.
    """
    outcome = "nothing was listed"
    token, repo, api_url = _api_access(repo, outcome)
    try:
        commits = first_parent_since_added(checkout, FORECAST_WORKFLOW)
        recorded = recorded_merges(checkout)
        unrecorded = [
            sha for sha in commits if sha not in recorded and merged_pull_request(repo, sha, token, api_url) is not None
        ]
    except GithubError as exc:
        raise CommandFailed(None, f"could not read {repo} from the API: {exc}; {outcome}") from None
    except (GitHistoryError, OSError, ValueError) as exc:
        raise CommandFailed(None, f"{exc}; {outcome}") from None
    for sha in unrecorded:
        print(sha)


def forecast(
    merge_commit: str,
    repo: str | None,
    plans: Plans,
    catalog: Path,
    base: Path,
    controls: Path,
    ledger_out: Path,
    as_of: datetime,
    checkout: Path,
) -> None:
    """Write one Change Forecast Record for the pull request `merge_commit` merged, or write nothing and say why.

    Nothing is written, and the exit is 0, when the commit is not the merge commit of a pull request, when it is
    one commit of a rebase merge (a `::warning::` names it), when the change has no Forecast, or when `origin/main`,
    fetched in `checkout` just before writing, already records the merge. A missing token or repository, an API or
    fetch failure and any unusable input exit 1 naming the cause, with nothing written. The Forecast is
    the one `check` gives for the same plans and `base`; `as_of` stamps it; `checked_head` is the head of the latest
    completed Resilience Check run of the pull request, or null.
    """
    token, repo, api_url = _api_access(repo, "nothing was written")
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
        commits = pull_request_commits(repo, pull.number, token, api_url)
        runs = list_completed_runs(repo, WORKFLOW, None, token, api_url, branch=pull.head_ref, head_shas=commits)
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
    except (OSError, ValueError) as exc:
        raise CommandFailed(ledger_out, exc) from exc
    try:
        fetch_main(checkout)  # a parallel writer may have pushed since the checkout was made
        recorded = recorded_merges(checkout)
    except (GitHistoryError, OSError, ValueError) as exc:
        raise CommandFailed(None, f"{exc}; nothing was written") from None
    if merge_commit in recorded:
        print(f"{merge_commit} already has a Change Forecast Record on origin/main; nothing was written")
        return
    try:
        written = write_record(ledger_out, record)
    except (OSError, ValueError) as exc:
        raise CommandFailed(ledger_out, exc) from exc
    print(f"{written}: Change Forecast Record for {repo}#{pull.number}, Controls: {', '.join(record.controls)}")


def what_if(directory: Path, catalog: Path, base: Path) -> None:
    """Write `directory`'s comparison: its plans' change scored without and with its hypothetical record.

    Both sides are scored by `core.check.score` at the directory's pinned `as_of`, from the inputs under `base`, so
    the same files give the same bytes. Any unusable file exits 1 naming it, with nothing written; so does a ledger
    record that would stand in front of the hypothetical one, which then would not be what it claims.
    """
    try:
        hypothetical = load_what_if(directory)
    except InputFileError as exc:
        raise UnusableInput(exc.path, exc.reason) from None
    record, as_of = hypothetical.record, hypothetical.as_of
    plans = Plans(directory / "base-plan.json", directory / "head-plan.json")
    read = read_change(plans, catalog, base, as_of)
    inputs = read.inputs
    for known in inputs.records:
        if (
            known.kind == "experiment"
            and known.body.target_component == record.body.target_component
            and known.body.started_at <= as_of
            and (known.body.started_at > record.body.started_at or known.recorded_at > record.recorded_at)
        ):
            raise UnusableInput(
                hypothetical.record_path,
                f"ledger record {known.record_id} is newer, so this record would not be the "
                f"{record.body.target_component} evidence at {as_of:%Y-%m-%dT%H:%M:%SZ}",
            )
    with judging(plans, inputs.policies):
        without, with_fallback = (
            score(
                read.base_graph,
                read.head_graph,
                inputs.incomplete_catalog,
                ConftestEvaluator(inputs.policies),
                as_of=as_of,
                records=records,
                planned_resources=read.resources,
                base_planned=read.base_values,
                head_planned=read.head_values,
                tier_data=inputs.tier_data,
                cost_model=inputs.cost_model,
                base_catalog=inputs.base_catalog,
            )
            for records in (inputs.records, [*inputs.records, record])
        )
    try:
        comparison = compare(without, with_fallback, as_of=as_of, what_if_record_id=record.record_id)
    except ValueError as exc:
        raise CommandFailed(directory, exc) from exc
    path = directory / WHAT_IF_COMPARISON
    try:
        path.write_bytes(canonical_json_bytes(comparison.model_dump(mode="json")))
    except OSError as exc:
        raise CommandFailed(path, exc) from exc
    print(f"{path}: written")


def register(commands: flags.Commands) -> None:
    command = commands.add_parser(
        "forecast", help="write the Change Forecast Record of the pull request a merge commit merged"
    )
    command.add_argument(
        "action",
        nargs="?",
        choices=["pending"],
        help="list the pull request merges on origin/main that have no record; writes nothing",
    )
    command.add_argument(
        "--what-if",
        nargs="?",
        const=WHAT_IF,
        type=Path,
        metavar="DIR",
        help="write the with- and without-fallback comparison of DIR's hypothetical record and plans "
        "(default DIR: what-if); records nothing",
    )
    # Required unless the action is `pending`, which `_run` checks: argparse cannot say that.
    command.add_argument("--merge-commit", help="the merge commit on the base branch (required to write)")
    command.add_argument("--repo", help="OWNER/REPO (default: GITHUB_REPOSITORY)")
    command.add_argument("--base-plan", type=Path, help="`terraform show -json` of the base plan (required to write)")
    command.add_argument("--head-plan", type=Path, help="`terraform show -json` of the head plan (required to write)")
    flags.add_catalog(command)
    flags.add_base(command)
    flags.add_controls(command)
    command.add_argument(
        "--ledger-out",
        type=Path,
        default=flags.LEDGER,
        help="Evidence Ledger directory to write to (default: evidence/ledger)",
    )
    command.add_argument(
        "--checkout",
        type=Path,
        default=Path(),
        help="git checkout whose origin/main says what is recorded (default: .)",
    )
    command.add_argument("--as-of", type=flags.rfc_3339, help="UTC RFC 3339 time with Z (required to write)")
    command.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.what_if is not None:
        refused = {
            "pending": args.action or (args.what_if == Path("pending") or None),
            "--merge-commit": args.merge_commit,
            "--base-plan": args.base_plan,
            "--head-plan": args.head_plan,
            "--as-of": args.as_of,
        }
        if given := [name for name, value in refused.items() if value is not None]:
            parser.error(f"--what-if takes no {', '.join(given)}")
        what_if(args.what_if, args.catalog, args.base)
        return
    if args.action == "pending":
        pending(args.repo, args.checkout)
        return
    required = {
        "--merge-commit": args.merge_commit,
        "--base-plan": args.base_plan,
        "--head-plan": args.head_plan,
        "--as-of": args.as_of,
    }
    missing = [flag for flag, value in required.items() if value is None]
    if missing:
        parser.error(f"the following arguments are required: {', '.join(missing)}")
    forecast(
        args.merge_commit,
        args.repo,
        Plans(args.base_plan, args.head_plan),
        args.catalog,
        args.base,
        args.controls,
        args.ledger_out,
        args.as_of,
        args.checkout,
    )
