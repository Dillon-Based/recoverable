"""`recoverable slo harvest`: the day's completed check runs become `slo/sli/<day>.jsonl`."""

import datetime
import os
import sys
from pathlib import Path

from recoverable.adapters.github import GithubError, list_completed_runs
from recoverable.adapters.ledger_store import load_records, write_sli_file
from recoverable.adapters.slo_file import load_slos
from recoverable.cli.discover import _fail, valid_catalog
from recoverable.cli.runbooks import _load_graph
from recoverable.core.slo import day_end, freshness_point, harvest_points, points_to_bytes
from recoverable.core.status import dependency_statuses

WORKFLOW = "resilience-check.yml"


def harvest(
    day: datetime.date,
    repo: str | None,
    slos: Path,
    out: Path,
    graph: Path = Path("state/graph.json"),
    catalog: Path = Path("services.yaml"),
    ledger: Path = Path("evidence/ledger"),
) -> None:
    """Write the day's file create-only, with its freshness point; exit 1 with a message, before any API call if the file exists."""
    target = out / f"{day.isoformat()}.jsonl"
    if target.exists():
        _fail(target, "already exists; a day is harvested once")
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN is not set; nothing was written", file=sys.stderr)
        raise SystemExit(1)
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        print("give --repo or set GITHUB_REPOSITORY; nothing was written", file=sys.stderr)
        raise SystemExit(1)
    try:
        definitions = load_slos(slos).slos
    except ValueError as exc:
        _fail(slos, exc)
    threshold = next((s.threshold_seconds for s in definitions if s.sli == "check-latency"), None)
    if threshold is None:
        _fail(slos, "no check-latency SLO with a threshold_seconds")
    valid_catalog(catalog)
    parsed = _load_graph(graph)
    try:
        records = load_records(ledger)
    except (OSError, UnicodeError, ValueError) as exc:
        _fail(ledger, exc)
    freshness = freshness_point(dependency_statuses(parsed, records, as_of=day_end(day)), day)
    try:
        runs = list_completed_runs(
            repo, WORKFLOW, day, token, os.environ.get("GITHUB_API_URL") or "https://api.github.com"
        )
    except GithubError as exc:
        print(f"could not read the runs of {repo}: {exc}; nothing was written", file=sys.stderr)
        raise SystemExit(1) from None
    data = points_to_bytes((*harvest_points(runs, day, threshold), freshness))
    try:
        path = write_sli_file(out, day, data)
    except OSError as exc:
        _fail(target, exc)
    print(f"{path}: {data.count(10)} points written")
