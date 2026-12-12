"""The `dashboard` CI job runs the Tier 2 checks, and the dashboard fixtures are valid exports."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.p1

PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def _job(repo_root: Path) -> dict:
    return yaml.safe_load((repo_root / ".github/workflows/test.yml").read_text())["jobs"]["dashboard"]


def _runs(job: dict) -> list[str]:
    return [" ".join(s["run"].split()) for s in job["steps"] if "run" in s]


@pytest.mark.covers("8.1:AC-4")
def test_dashboard_job_always_runs_and_fails_closed(repo_root: Path) -> None:
    job = _job(repo_root)
    assert "if" not in job and "continue-on-error" not in job


@pytest.mark.covers("8.1:AC-4")
def test_dashboard_job_pins_every_action_to_a_sha(repo_root: Path) -> None:
    uses = [step["uses"] for step in _job(repo_root)["steps"] if "uses" in step]
    assert uses and all(PINNED.match(u) for u in uses)


@pytest.mark.covers("8.1:AC-4")
def test_dashboard_job_runs_on_node_24(repo_root: Path) -> None:
    node = next(s for s in _job(repo_root)["steps"] if s.get("uses", "").startswith("actions/setup-node@"))
    assert str(node["with"]["node-version"]) == "24"


@pytest.mark.covers("8.1:AC-4")
def test_dashboard_job_installs_then_checks_types_and_tests_in_the_dashboard(repo_root: Path) -> None:
    job = _job(repo_root)
    runs = _runs(job)
    for command in ("npm ci", "npm run types:check", "npx tsc --noEmit", "npm test"):
        assert command in runs
    assert runs.index("npm ci") < runs.index("npm run types:check")
    assert job["defaults"]["run"]["working-directory"] == "dashboard"


def test_dashboard_job_builds_the_site_and_runs_the_playwright_smoke_test(repo_root: Path) -> None:
    runs = [" ".join(s["run"].split()) for s in _job(repo_root)["steps"] if "run" in s]
    for command in ("./scripts/build-pages.sh", "npx playwright install --with-deps chromium", "npm run smoke"):
        assert command in runs
    assert runs.index("./scripts/build-pages.sh") < runs.index("npm run smoke")
    package = json.loads((repo_root / "dashboard/package.json").read_text())
    assert package["scripts"]["smoke"] == "playwright test"
    assert "preview" in package["scripts"]


def test_dashboard_package_pins_node_and_dependencies(repo_root: Path) -> None:
    package = json.loads((repo_root / "dashboard/package.json").read_text())
    assert package["engines"]["node"] == ">=24"
    versions = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    assert versions and all(re.fullmatch(r"\d+\.\d+\.\d+", v) for v in versions.values())
    assert (repo_root / "dashboard/package-lock.json").is_file()


def test_dashboard_fixtures_validate_against_the_schema(repo_root: Path) -> None:
    fixtures = sorted((repo_root / "dashboard/test/fixtures").glob("*.json"))
    assert fixtures
    schema = json.loads((repo_root / "schemas/site-data.schema.json").read_text())
    statuses = set()
    try:
        import jsonschema
    except ImportError:
        from recoverable.core.model.site_data import SiteData

        validate = lambda doc: SiteData.model_validate(doc)  # noqa: E731
    else:
        validate = lambda doc: jsonschema.validate(doc, schema)  # noqa: E731
    for path in fixtures:
        doc = json.loads(path.read_text())
        validate(doc)
        statuses |= {d["status"] for s in doc["business_services"] for d in s["dependencies"]}
    assert statuses == {"Untested", "Passing", "Failing", "Stale"}
