"""The PR gate runs the Neo4j equivalence tests against a service container (R8 R3, R-012).

The `graphdb` job uses the same image as `graphdb/compose.yaml`, runs `make test-graphdb`
and reconciles executed against discovered tests, so it cannot pass by selecting none.
The `test` job stays offline: every pytest selection there excludes `graphdb`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.p1


def _jobs(repo_root: Path) -> dict:
    return yaml.safe_load((repo_root / ".github/workflows/test.yml").read_text())["jobs"]


def _runs(job: dict) -> list[str]:
    return [" ".join(step["run"].split()) for step in job["steps"] if "run" in step]


@pytest.mark.covers("10.3:AC-1", "10.3:AC-2")
def test_graphdb_job_runs_the_tests_against_the_compose_image(repo_root: Path) -> None:
    compose = yaml.safe_load((repo_root / "graphdb/compose.yaml").read_text())["services"]["neo4j"]
    job = _jobs(repo_root)["graphdb"]
    neo4j = job["services"]["neo4j"]

    assert neo4j["image"] == compose["image"]
    assert neo4j["env"]["NEO4J_AUTH"] == "none"
    assert "7687:7687" in neo4j["ports"]
    assert "--health-cmd \"cypher-shell 'RETURN 1' || exit 1\"" in neo4j["options"]
    assert "if" not in job and "continue-on-error" not in job
    runs = _runs(job)
    assert "make test-graphdb" in runs
    assert any(re.search(r"reconcile_test_counts\.py \S+ graphdb$", run) for run in runs)


@pytest.mark.covers("2.4:AC-2", "10.1:AC-2", "10.2:AC-2")
def test_default_test_job_stays_offline(repo_root: Path) -> None:
    job = _jobs(repo_root)["test"]
    selections = [run for run in _runs(job) if "pytest" in run]

    assert "services" not in job
    assert selections and all("not graphdb" in run for run in selections)
