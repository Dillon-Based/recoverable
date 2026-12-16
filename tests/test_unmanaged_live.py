"""R4 on the deployed estate: Discovery lists no managed or excluded resource. Operator only."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from recoverable.adapters.exclusions import load_exclusions
from recoverable.adapters.resource_explorer import list_live, resource_exists
from recoverable.adapters.terraform import read_state
from recoverable.core.unmanaged import find_unmanaged
from tests.support import plans

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.timeout(120)
@pytest.mark.covers("3.5:AC-1")
def test_live_discovery_lists_no_managed_or_excluded_resource(tmp_path: Path) -> None:
    state = tmp_path / "state.json"  # holds the database password; pytest removes it
    state.write_bytes(
        subprocess.run(
            ["terraform", f"-chdir={REPO_ROOT / 'infra/estate'}", "show", "-json"], check=True, capture_output=True
        ).stdout
    )
    snapshot = read_state(state, plans.COMMITTED_PLAN)

    found = find_unmanaged(
        list_live(),
        snapshot.managed_arns,
        snapshot.managed_ids,
        load_exclusions(REPO_ROOT / "unmanaged-exclusions.yaml"),
        resource_exists,
    )

    # A resource made by hand in the console is the only thing that may appear.
    # The message is what the live results record keeps, so it names every resource.
    names = [f"{r.type} {r.id}" for r in found]
    assert not names, "unmanaged: " + "; ".join(names)
