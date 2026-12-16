"""Shared result format used by the operator commands and live pytest runner."""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

SCHEMA_VERSION = "0.1.0"
INITIATIVE = "recoverable"
PRODUCER = "make test-live (pytest live results plugin)"
STATUSES = ("pass", "fail", "blocked", "skipped")
_LEDGER = Path("evidence/ledger")
# What `make demo` rewrites in the checkout. It is what a run observed, not the code it ran.
_GENERATED = ("state/graph.json", "state/observed.json", "what-if/redis-fallback-forecast.json")
_COVERS = re.compile(r"^(\d+)\.(\d+):(AC-\d+|verify)$")
_LEGACY_NODEID = re.compile(r"^`([^`]+)` ")


def code_changes(root: Path, *, untracked: bool) -> list[str]:
    """Uncommitted paths under `root` that stop a live observation being attributed to HEAD.

    A demo's own outputs do not: the generated files, the Runbooks and new ledger records.
    Editing or deleting a committed ledger record does. Raises CalledProcessError outside git.
    """

    def git(*args: str) -> list[str]:
        out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout
        return [path for path in out.split("\0") if path]

    changed = set(git("diff", "--name-only", "--no-renames", "-z", "HEAD"))
    if untracked:
        changed |= set(git("ls-files", "-z", "--others", "--exclude-standard"))
    rewritten = set(
        git("diff", "--name-only", "--no-renames", "--diff-filter=DMTUXB", "-z", "HEAD", "--", str(_LEDGER))
    )
    return sorted(rewritten | {path for path in changed if not _is_run_output(Path(path))})


def same_code(root: Path, commit: str) -> bool:
    """Whether HEAD runs the code `commit` ran: the two differ only in run outputs.

    A squash merge and a bot's ledger commit both give a new sha to the same code.
    """

    def differing(*args: str) -> list[str]:
        out = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", "-z", *args],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return [path for path in out.split("\0") if path]

    rewritten = differing("--diff-filter=DMTUXB", commit, "HEAD", "--", str(_LEDGER))
    return not rewritten and all(_is_run_output(Path(path)) for path in differing(commit, "HEAD"))


def _is_run_output(path: Path) -> bool:
    return (
        path.as_posix() in _GENERATED
        or (path.parent == Path("runbooks") and path.suffix == ".md")
        or (path.is_relative_to(_LEDGER) and path.suffix == ".jsonl")
    )


def requirement_id(covers_id: str) -> str:
    """`1.5:AC-2` -> `recoverable--e1-s5--AC-2`, the id the trace's oracle uses."""
    match = _COVERS.match(covers_id)
    if not match:
        raise ValueError(f"not a covers id: {covers_id!r}")
    epic, story, local = match.groups()
    return f"{INITIATIVE}--e{epic}-s{story}--{local}"


def observed(
    nodeid: str, covers: list[str], status: str, evidence: str, observed_at: str, source_sha: str
) -> list[dict]:
    """The records one test run contributes: one per criterion it covers. Ids are assigned by `merge`."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    return [
        {
            "requirement_id": requirement_id(c),
            "title": nodeid,
            "status": status,
            "evidence": evidence,
            "observed_at": observed_at,
            "source_sha": source_sha,
        }
        for c in covers
    ]


def _story_ref(req_id: str) -> str:
    match = re.match(rf"^{INITIATIVE}--e(\d+)-s(\d+)--", req_id)
    return f"{match.group(1)}.{match.group(2)}" if match else "x"


def _nodeid(record: dict) -> str:
    title = record["title"]
    # The PR recorder put the short test name in the title and the node id in evidence.
    match = _LEGACY_NODEID.match(record.get("evidence", ""))
    if match and match[1].partition("::")[2] == title:
        return match[1]
    return title


def merge(existing: list[dict], new: list[dict]) -> list[dict]:
    """Replace earlier records for the same test and criterion; keep the rest.

    The trace treats a pass beside a fail for one criterion as contradicted, so a
    re-run replaces its record rather than appending. Ids are `<epic>.<story>-LIVE-<NNN>`,
    numbered in (criterion, test) order so the same set of records keeps the same ids.
    """
    replaced = {(r["requirement_id"], _nodeid(r)) for r in new}
    kept = [r for r in existing if (r["requirement_id"], _nodeid(r)) not in replaced]
    records = sorted(kept + new, key=lambda r: (r["requirement_id"], _nodeid(r)))
    counters: dict[str, int] = defaultdict(int)
    out = []
    for r in records:
        ref = _story_ref(r["requirement_id"])
        counters[ref] += 1
        out.append({"id": f"{ref}-LIVE-{counters[ref]:03d}", **{k: v for k, v in r.items() if k != "id"}})
    return out


def document(
    results: list[dict], source_sha: str, observed_at: str, *, producer: str = PRODUCER, dirty: bool = False
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "source_sha": source_sha,
        "observed_at": observed_at,
        "producer": f"{producer}; working tree had uncommitted changes" if dirty else producer,
        "results": results,
    }


def load(path: Path) -> list[dict]:
    """Earlier results, or none when the file is missing, unreadable or another schema major."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or str(data.get("schema_version", "")).split(".")[0] != SCHEMA_VERSION.split(".")[0]:
        return []
    rows = data.get("results", [])
    if not isinstance(rows, list):
        return []
    # Older producers can put provenance only at document level.
    return [
        {"source_sha": data.get("source_sha", ""), "observed_at": data.get("observed_at", ""), **row}
        for row in rows
        if isinstance(row, dict) and row.get("requirement_id") and row.get("title")
    ]


def write(path: Path, document: dict) -> None:
    """Write a complete document before replacing the prior results."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False) as scratch:
        json.dump(document, scratch, indent=2)
        scratch.write("\n")
        scratch.close()
        Path(scratch.name).replace(path)


def record(
    path: Path,
    results: list[dict],
    source_sha: str,
    observed_at: str,
    *,
    producer: str = PRODUCER,
    dirty: bool = False,
) -> int:
    """Merge under a lock so another producer's rows cannot disappear."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Lock the stable parent directory, since the writer atomically replaces the file.
    lock = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        merged = merge(load(path), results)
        write(path, document(merged, source_sha, observed_at, producer=producer, dirty=dirty))
    finally:
        os.close(lock)
    return len(merged)
