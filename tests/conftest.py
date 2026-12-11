"""Shared fixtures. Helpers live as pure functions in tests/support and
tests/builders.py; fixtures only wire them in (pure function -> fixture)."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.core.model.control_map import ControlMap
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


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Reject malformed `covers` ids. Then the second guard on top of `-m "not live"`:
    live tests run only when the operator opts in, so a stray `-m p0` can never reach AWS from CI."""
    if errors := covers_errors(items):
        raise pytest.UsageError("malformed covers marker:\n  " + "\n  ".join(errors))
    if os.environ.get("RECOVERABLE_LIVE") == "1":
        return
    skip_live = pytest.mark.skip(reason="live: set RECOVERABLE_LIVE=1 after `make demo` (operator only)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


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
