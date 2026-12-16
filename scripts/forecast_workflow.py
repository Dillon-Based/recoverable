"""Reconcile main in a read-only job, then publish the validated batch under repo-writer."""

from __future__ import annotations

import argparse
import os
import subprocess
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal

from recoverable.adapters.git_blobs import blob_id
from recoverable.adapters.git_history import fetch_main, first_parent_since_added
from recoverable.adapters.ledger_store import parse_records, write_record
from recoverable.cli.flags import LEDGER
from recoverable.cli.forecast import FORECAST_WORKFLOW, recorded_merges

if TYPE_CHECKING:
    from recoverable.core.model.record import ForecastRecord


def output(line: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
        print(line, file=stream)


def report(line: str) -> None:
    print(line)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as stream:
        print(line, file=stream)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).removesuffix("\n")


def timestamp(sha: str) -> datetime:
    return datetime.fromtimestamp(int(git("show", "-s", "--format=%ct", sha)), UTC)


@contextmanager
def worktree(path: Path, revision: str) -> Generator[Path]:
    git("worktree", "add", "--detach", str(path), revision)
    try:
        yield path
    finally:
        git("worktree", "remove", "--force", str(path))


def compute_merge(sha: str, candidates: Path) -> Literal["written", "skipped", "failed"]:
    """Plan one merge and forecast it; `written` when that left a candidate record in `candidates`."""
    print(f"Planning {sha}", flush=True)
    with (
        TemporaryDirectory() as directory,
        worktree(Path(directory) / "base", sha + "^1") as base,
        worktree(Path(directory) / "head", sha) as head,
    ):
        root = Path(directory)
        plans = root / "plans"
        result = subprocess.run(["scripts/plan-change.sh", base, head, plans], check=False)
        if result.returncode:
            print(f"::error::Planning failed for {sha}")
            return "failed"
        ledger = root / "ledger"
        subprocess.run(
            [
                "recoverable",
                "forecast",
                "--merge-commit",
                sha,
                "--base-plan",
                plans / "base.json",
                "--head-plan",
                plans / "head.json",
                "--base",
                base,
                "--catalog",
                head / "services.yaml",
                "--as-of",
                timestamp(sha).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "--ledger-out",
                ledger,
            ],
            check=True,
        )
        files = list(ledger.rglob("*.jsonl"))
        if not files:
            return "skipped"
        (candidate,) = files
        (candidates / f"{sha}.jsonl").write_bytes(candidate.read_bytes())
    return "written"


def compute(candidates: Path) -> None:
    fetch_main(Path.cwd())
    pending = subprocess.check_output(["recoverable", "forecast", "pending"], text=True).splitlines()
    candidates.mkdir()
    report(f"Pending merges: {len(pending)}")
    outcomes: dict[str, list[str]] = {"written": [], "skipped": [], "failed": []}
    for sha in pending:
        outcomes[compute_merge(sha, candidates)].append(sha)
    count, skipped, failed = len(outcomes["written"]), len(outcomes["skipped"]), outcomes["failed"]
    report(
        f"Plans attempted: {len(pending)}, skipped: {skipped}, candidates: {count}, failed SHAs: {', '.join(failed) or 'none'}"
    )
    if not count:
        report("Published: 0")
    output(f"count={count}")
    output(f"failed={len(failed)}")


def validate(candidates: Path, count: int) -> list[ForecastRecord]:
    entries = list(candidates.iterdir())
    if len(entries) != count or count <= 0:
        raise ValueError("Unexpected candidate count")
    eligible = set(first_parent_since_added(Path.cwd(), FORECAST_WORKFLOW))
    batch = []
    for path in entries:
        if path.is_symlink() or not path.is_file() or path.suffix != ".jsonl":
            raise ValueError(f"Unexpected entry {path}")
        (record,) = parse_records([(path, path.read_bytes())])
        if record.kind != "forecast":
            raise ValueError(f"Unexpected record kind in {path}")
        body = record.body
        sha = body.merge_commit
        # One exact filename per SHA also excludes repeated merges.
        if path.name != f"{sha}.jsonl" or sha not in eligible:
            raise ValueError(f"Unexpected merge in {path}")
        if git("rev-parse", sha + "^1") != body.base_commit or timestamp(sha) != body.as_of:
            raise ValueError(f"Wrong parent or time for {sha}")
        batch.append(record)
    return batch


def verify(initial: str, additions: dict[str, Path], hashes: dict[Path, str]) -> None:
    # Include upstream edits that arrived since checkout, even on the last retry.
    subprocess.run(["recoverable", "ledger-guard", "--base", initial], check=True)
    changes = git("diff", "--no-renames", "--name-status", "-z", "origin/main", "HEAD").split("\0")
    expected = [item for path in sorted(additions.values()) for item in ("A", str(path))]
    if changes != [*expected, ""]:
        raise ValueError("Expected only the forecast additions")
    for path in additions.values():
        if git("rev-parse", f"HEAD:{path}") != hashes[path]:
            raise ValueError(f"Unexpected content for {path}")


def publish(candidates: Path, count: int) -> None:
    initial = git("rev-parse", "HEAD")
    fetch_main(Path.cwd())
    git("merge", "--ff-only", "origin/main")
    batch = validate(candidates, count)
    recorded = recorded_merges(Path.cwd())
    additions = {r.body.merge_commit: write_record(LEDGER, r) for r in batch if r.body.merge_commit not in recorded}
    if not additions:
        report("Published: 0 (all already recorded)")
        return
    hashes = {path: blob_id(path.read_bytes()) for path in additions.values()}
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("add", "--", *map(str, additions.values()))
    git("commit", "-m", "forecast: append Change Forecast Records")
    for attempt in range(5):
        verify(initial, additions, hashes)
        if subprocess.run(["git", "push", "origin", "HEAD:main"], check=False).returncode == 0:
            output("pushed=true")
            report(f"Published: {len(additions)}")
            return
        if attempt == 4:
            raise RuntimeError("Could not push after 5 attempts")
        fetch_main(Path.cwd())
        try:
            git("rebase", "origin/main")
        except subprocess.CalledProcessError:
            git("rebase", "--abort")
            raise
        duplicates = recorded_merges(Path.cwd()).intersection(additions)
        if duplicates:
            for sha in duplicates:
                git("restore", "--source=origin/main", "--staged", "--worktree", "--", str(additions.pop(sha)))
            if not additions:
                report("Published: 0 (all recorded during retry)")
                return
            git("commit", "--amend", "--no-edit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=("compute", "publish"))
    parser.add_argument("candidates", type=Path)
    parser.add_argument("--count", type=int, default=0)
    args = parser.parse_args()
    start = time.monotonic()
    try:
        if args.job == "compute":
            compute(args.candidates)
        else:
            publish(args.candidates, args.count)
    finally:
        report(f"{args.job} elapsed: {time.monotonic() - start:.1f}s")
