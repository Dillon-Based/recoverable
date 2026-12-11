"""Pure helpers that turn live-test outcomes into `live-verification-results.json`.

The file is the TEA trace workflow's record of runtime verification (schema 0.1.0). A result
counts as coverage only with a unique id, a `requirement_id` the oracle knows, status `pass`
and a `source_sha` equal to the commit under trace, so each result carries the commit it was
observed on. Plain functions here; `live_results_plugin.py` only wires pytest to them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_VERSION = "0.1.0"
STATUSES = ("pass", "fail", "blocked", "skipped")
# `recoverable--e1-s5--AC-2` -> story "1.5". Any other requirement id is its own target.
_STORY = re.compile(r"^[\w-]*?--e(\d+)-s(\d+)--")
# The evidence of a result starts with the test's node id, which is how a later partial run
# finds the entries it replaces: "`tests/x.py::test_y` passed in 3.2 s".
_EVIDENCE_TEST = re.compile(r"^`([^`]+)` ")


@dataclass(frozen=True)
class Outcome:
    """What one live test did, for one requirement it covers."""

    nodeid: str
    requirement_id: str
    status: str
    detail: str
    observed_at: str


def status_for(when: str, outcome: str) -> str | None:
    """The result status of a pytest report, or None while the test is still running.

    A failing call is `fail`. A setup error means the check never ran, so it is `blocked`,
    not a verdict on the estate. A skip or an expected failure is `skipped`.
    """
    if when == "call":
        return {"passed": "pass", "failed": "fail", "skipped": "skipped"}[outcome]
    if when == "setup" and outcome == "failed":
        return "blocked"
    if when == "setup" and outcome == "skipped":
        return "skipped"
    return None


def target_for(requirement_id: str) -> str:
    match = _STORY.match(requirement_id)
    return f"{match[1]}.{match[2]}" if match else requirement_id


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _result(outcome: Outcome, source_sha: str) -> dict:
    return {
        "requirement_id": outcome.requirement_id,
        "title": outcome.nodeid.split("::", 1)[-1],
        "status": outcome.status,
        "evidence": f"`{outcome.nodeid}` {outcome.detail}",
        "observed_at": outcome.observed_at,
        "source_sha": source_sha,
    }


def _tested(result: Mapping) -> str | None:
    match = _EVIDENCE_TEST.match(result.get("evidence", ""))
    return match[1] if match else None


def merge(
    existing: Mapping | None, outcomes: Iterable[Outcome], *, source_sha: str, producer: str, observed_at: str
) -> dict:
    """The document after this run: its outcomes replace earlier ones for the same tests.

    Results for tests this run did not execute are kept with the sha they were observed on,
    so a partial run such as `-k test_iam` never erases the rest, and trace still flags the
    old ones as stale once the commit has moved on. Ids are reassigned per target in order.
    """
    outcomes = list(outcomes)
    ran = {o.nodeid for o in outcomes}
    kept = [
        r for r in (existing or {}).get("results", [])
        if "requirement_id" in r and _tested(r) not in ran
    ]
    fresh = [_result(o, source_sha) for o in sorted(outcomes, key=lambda o: (o.nodeid, o.requirement_id))]
    counters: dict[str, int] = {}
    results = []
    for result in sorted(kept + fresh, key=lambda r: (target_for(r["requirement_id"]), r["requirement_id"], _tested(r) or "")):
        target = target_for(result["requirement_id"])
        counters[target] = counters.get(target, 0) + 1
        results.append({"id": f"{target}-LIVE-{counters[target]:03d}", **result})
    return {
        "schema_version": SCHEMA_VERSION,
        "source_sha": source_sha,
        "observed_at": observed_at,
        "producer": producer,
        "results": results,
    }


def load(path: Path) -> dict | None:
    """The existing document, or None when there is none or it is not ours to extend."""
    try:
        document = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(document, dict) or str(document.get("schema_version", "")).split(".")[0] != SCHEMA_VERSION.split(".")[0]:
        return None
    return document


def write(path: Path, document: Mapping) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(path.name + ".tmp")
    scratch.write_text(json.dumps(document, indent=2) + "\n")
    scratch.replace(path)
