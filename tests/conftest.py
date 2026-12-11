"""Shared fixtures. Helpers live as pure functions in tests/support and
tests/builders.py; fixtures only wire them in (pure function -> fixture)."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.core.model.control_map import ControlMap
from tests.support import live_results
from tests.support.ids import ulid_sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

# One fixed instant for every test. The core takes `as_of` as an argument (AD-5),
# so Stale/Lapsed answers never depend on when the suite runs.
FIXED_AS_OF = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


# `@pytest.mark.covers("5.2:AC-3")` names a criterion as `<epic>.<story>:<localId>`,
# the ids the traceability matrix uses, so a criterion's tests are one grep away.
COVERS_ID = re.compile(r"^\d+\.\d+:(AC-\d+|verify)$")


def covers_errors(items: list[pytest.Item]) -> list[str]:
    """Every `covers` marker with no ids or an id outside the `<epic>.<story>:<localId>` form."""
    errors = []
    for item in items:
        for mark in item.iter_markers("covers"):
            if not mark.args:
                errors.append(f"{item.nodeid}: covers() names no criterion")
            errors += [f"{item.nodeid}: covers id {a!r}" for a in mark.args if not (isinstance(a, str) and COVERS_ID.match(a))]
    return errors


# `make test-live` passes `--live-results`: each live test's outcome is recorded per
# criterion it `covers`, in the trace workflow's live-verification-results.json.
LIVE_COVERS = pytest.StashKey[dict[str, list[str]]]()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-results",
        metavar="PATH",
        default=None,
        help="record live test outcomes per covered criterion into this live-verification-results.json",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Reject malformed `covers` ids. Then the second guard on top of `-m "not live"`:
    live tests run only when the operator opts in, so a stray `-m p0` can never reach AWS from CI."""
    if errors := covers_errors(items):
        raise pytest.UsageError("malformed covers marker:\n  " + "\n  ".join(errors))
    config.stash[LIVE_COVERS] = {
        item.nodeid: [a for mark in item.iter_markers("covers") for a in mark.args] for item in items if "live" in item.keywords
    }
    if os.environ.get("RECOVERABLE_LIVE") == "1":
        return
    skip_live = pytest.mark.skip(reason="live: set RECOVERABLE_LIVE=1 after `make demo` (operator only)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


class LiveResults:
    """Registered only with `--live-results`: collects each live test's phase outcomes,
    then writes the results file and says what it holds."""

    def __init__(self, config: pytest.Config, path: Path) -> None:
        self.config, self.path, self.runs = config, path, {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.nodeid not in self.config.stash.get(LIVE_COVERS, {}):
            return
        run = self.runs.setdefault(report.nodeid, {"phases": {}, "duration": 0.0, "message": ""})
        run["phases"][report.when] = report.outcome
        run["duration"] += report.duration
        if report.outcome != "passed" and not run["message"]:
            crash = getattr(report.longrepr, "reprcrash", None)
            text = crash.message if crash is not None else str(report.longrepr or "")
            run["message"] = f"{report.when} {report.outcome}: " + " ".join(text.split())[:300]

    def pytest_terminal_summary(self, terminalreporter) -> None:
        if not self.runs:
            return
        root = Path(self.config.rootpath)
        try:
            head = _git(root, "rev-parse", "HEAD")
            dirty = bool(_git(root, "status", "--porcelain", "--untracked-files=no"))
        except (OSError, subprocess.CalledProcessError):
            raise pytest.UsageError("--live-results needs a git commit to record the results against") from None
        # An uncommitted tree is not the commit HEAD names, so its observations carry no
        # sha and the trace reports them as invalid instead of counting them.
        sha = "" if dirty else head
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        new, unrecorded = [], []
        for nodeid, run in sorted(self.runs.items()):
            covers = self.config.stash[LIVE_COVERS].get(nodeid) or []
            if not covers:
                unrecorded.append(nodeid)
                continue
            evidence = run["message"] or f"passed in {run['duration']:.1f}s"
            new += live_results.observed(nodeid, covers, live_results.status_of(run["phases"]), evidence, now, sha)
        tr = terminalreporter
        tr.write_sep("-", "live verification results")
        if new:
            results = live_results.merge(live_results.load(self.path), new)
            live_results.write(self.path, live_results.document(results, sha, now, dirty=dirty))
            tr.write_line(f"{len(new)} result(s) from this run written to {self.path} ({len(results)} in the file)")
            if dirty:
                tr.write_line("WARNING: uncommitted changes; this run's results carry no source_sha and will not count in the trace")
        for nodeid in unrecorded:
            tr.write_line(f"not recorded (no covers marker): {nodeid}")


def pytest_configure(config: pytest.Config) -> None:
    option = config.getoption("--live-results")
    if option and os.environ.get("RECOVERABLE_LIVE") == "1" and not hasattr(config, "workerinput"):
        path = Path(option) if Path(option).is_absolute() else REPO_ROOT / option
        config.pluginmanager.register(LiveResults(config, path), "recoverable-live-results")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def graph_json() -> bytes:
    return (REPO_ROOT / "tests/fixtures/graph/graph.json").read_bytes()


@pytest.fixture
def repo_map() -> ControlMap:
    """The Control Map checked in under `controls/`."""
    return load_control_map(REPO_ROOT / "controls")


@pytest.fixture
def as_of() -> datetime:
    return FIXED_AS_OF


@pytest.fixture
def new_id() -> Callable[[], str]:
    """Deterministic ULID factory: the same test always sees the same ids."""
    ids = ulid_sequence(FIXED_AS_OF)
    return lambda: next(ids)
