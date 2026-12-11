"""`--live-results PATH`: record what the live tests observed, per requirement they cover.

A live test names the criteria it establishes with `@pytest.mark.covers("recoverable--e1-s5--AC-2")`.
After a run with `RECOVERABLE_LIVE=1`, each such test becomes one result per criterion in the file at
PATH (`tests/support/live_results.py` has the format). Nothing is written without the option, and
nothing is recorded when live tests were skipped for want of `RECOVERABLE_LIVE=1`, so an offline
run can never overwrite a recorded pass. Loaded for every run through `addopts` in pyproject.toml.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.support import live_results


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-results", metavar="PATH", default=None,
        help="write live-verification-results.json here for the tests marked `covers` (needs RECOVERABLE_LIVE=1)",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "covers(*requirement_ids): the acceptance criteria this live test establishes; recorded by --live-results"
    )
    config._live_outcomes = []  # type: ignore[attr-defined]


def _covered(item: pytest.Item) -> list[str]:
    return [str(r) for mark in item.iter_markers("covers") for r in mark.args]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = (yield).get_result()
    path = item.config.getoption("--live-results")
    if not path or os.environ.get("RECOVERABLE_LIVE") != "1" or not _covered(item):
        return
    status = live_results.status_for(report.when, report.outcome)
    if status is None:
        return
    if report.skipped and hasattr(report, "wasxfail"):
        status = "skipped"
    reason = ""
    if status in ("fail", "blocked") and call.excinfo is not None:
        reason = f": {call.excinfo.exconly().splitlines()[0][:200]}" if call.excinfo.exconly() else ""
    detail = {"pass": "passed", "fail": "failed", "blocked": "errored in setup", "skipped": "was skipped"}[status]
    item.config._live_outcomes += [  # type: ignore[attr-defined]
        live_results.Outcome(
            nodeid=item.nodeid, requirement_id=requirement, status=status,
            detail=f"{detail} in {report.duration:.1f} s{reason}", observed_at=live_results.utc_now(),
        )
        for requirement in _covered(item)
    ]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    config = session.config
    path = config.getoption("--live-results")
    outcomes = config._live_outcomes  # type: ignore[attr-defined]
    if not path or not outcomes:
        return
    root = Path(config.rootpath)
    try:
        sha = _git(root, "rev-parse", "HEAD")
        dirty = bool(_git(root, "status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.CalledProcessError):
        raise pytest.UsageError("--live-results needs a git commit to record the results against") from None
    producer = "pytest --live-results (tests/support/live_results_plugin.py)"
    if dirty:
        producer += "; working tree had uncommitted changes"
    target = Path(path)
    live_results.write(
        target,
        live_results.merge(live_results.load(target), outcomes, source_sha=sha, producer=producer, observed_at=live_results.utc_now()),
    )
    config.pluginmanager.get_plugin("terminalreporter").write_line(
        f"live results: {len(outcomes)} recorded in {target} against {sha[:12]}" + (" (dirty tree)" if dirty else "")
    )
