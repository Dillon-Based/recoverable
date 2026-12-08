"""`recoverable discover --plan`: the file it writes, exit codes and messages."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.builders import PROBE_TIMEOUT_S, STARTING_IMPACT_TOLERANCE_S
from tests.support import plans

AS_OF = "2026-12-08T00:00:00Z"
COMMITTED_CATALOG = Path(__file__).resolve().parents[2] / "services.yaml"


def _catalog(entry_point: str = "api") -> str:
    """One Business Service that enters at `entry_point`."""
    service = {
        "name": "View balance",
        "entry_point": entry_point,
        "probe": {"method": "GET", "path": "/balance", "timeout_s": PROBE_TIMEOUT_S, "expect_status": [200]},
        "impact_tolerance": {"seconds": STARTING_IMPACT_TOLERANCE_S, "label": "scaled for the demo"},
    }
    # JSON is YAML.
    return json.dumps({"components": [entry_point], "services": {"view-balance": service}})


def _run(cwd: Path, *args: str, catalog: str | None = _catalog()) -> subprocess.CompletedProcess[str]:
    """Run `discover` in `cwd`, with `catalog` as its default `services.yaml`."""
    if catalog is not None:
        (cwd / "services.yaml").write_text(catalog, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "discover", *args],
        cwd=cwd,
        env=os.environ,
        capture_output=True,
        text=True,
    )


def _plan_file(tmp_path: Path, document: object | None = None) -> str:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plans.two_service_plan() if document is None else document), encoding="utf-8")
    return str(path)


@pytest.mark.p0
def test_a_repeat_run_writes_the_same_bytes(tmp_path: Path) -> None:
    plan = _plan_file(tmp_path)
    output = tmp_path / "state/graph.json"

    first = _run(tmp_path, "--plan", plan, "--as-of", AS_OF)
    assert first.returncode == 0, first.stderr
    written = output.read_bytes()
    assert _run(tmp_path, "--plan", plan, "--as-of", AS_OF).returncode == 0

    assert output.read_bytes() == written
    document = json.loads(written)
    assert document["as_of"] == AS_OF
    assert document["basis"] == "plan"
    assert [(e["from"], e["to"]) for e in document["edges"]] == [("api", "ledger-svc")]


@pytest.mark.p1
def test_as_of_defaults_to_the_start_of_the_run(tmp_path: Path) -> None:
    before = datetime.now(UTC).replace(microsecond=0)

    result = _run(tmp_path, "--plan", _plan_file(tmp_path))

    assert result.returncode == 0, result.stderr
    as_of = json.loads((tmp_path / "state/graph.json").read_bytes())["as_of"]
    assert as_of.endswith("Z")
    assert before <= datetime.fromisoformat(as_of) <= datetime.now(UTC)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (None, "No such file"),
        ("{", "not JSON"),
        ('{"planned_values": {"root_module": {}}}', "configuration"),
        (json.dumps(plans.plan([plans.resource("aws_ecs_service.api", "API")], [])), "recoverable:component"),
        (json.dumps({**plans.plan([], []), "configuration": {"root_module": {"module_calls": {"m": {}}}}}),
         "child modules"),
    ],
    ids=["missing-file", "bad-json", "no-configuration", "bad-tag", "child-modules"],
)
def test_unusable_input_exits_1_and_writes_nothing(tmp_path: Path, content: str | None, problem: str) -> None:
    path = tmp_path / "plan.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")

    result = _run(tmp_path, "--plan", str(path), "--as-of", AS_OF)

    assert result.returncode == 1
    assert str(path) in result.stderr and problem in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "state").exists()


@pytest.mark.p1
@pytest.mark.parametrize("as_of", ["2026-12-08", "2026-12-08T00:00:00+01:00", "2026-13-08T00:00:00Z", "20261208"])
def test_a_bad_as_of_is_a_usage_error(tmp_path: Path, as_of: str) -> None:
    result = _run(tmp_path, "--plan", _plan_file(tmp_path), "--as-of", as_of)

    assert result.returncode == 2
    assert "RFC 3339" in result.stderr
    assert not (tmp_path / "state").exists()


@pytest.mark.p0
def test_the_committed_plan_becomes_the_estate_graph(tmp_path: Path) -> None:
    result = _run(
        tmp_path, "--plan", str(plans.COMMITTED_PLAN), "--catalog", str(COMMITTED_CATALOG), "--as-of", AS_OF,
        catalog=None,
    )

    assert result.returncode == 0, result.stderr
    document = json.loads((tmp_path / "state/graph.json").read_bytes())
    assert document["basis"] == "plan"
    assert len(document["components"]) == 6
    assert [(e["from"], e["to"]) for e in document["edges"]] == plans.COMMITTED_EDGES
    assert [(d["business_service"], d["component"]) for d in document["dependencies"]] == [
        ("make-a-payment", component)
        for component in ("api", "card-network", "ledger-svc", "payments-svc", "postgres", "redis")
    ] + [("view-balance", component) for component in ("api", "ledger-svc", "postgres")]
    assert all(d["critical"] and d["noncritical_reason"] is None for d in document["dependencies"])
    assert document["unmanaged_resources"] == []
    assert "9 Dependencies, Concentration Risks: api, ledger-svc, postgres" in result.stdout


@pytest.mark.p1
def test_an_entry_point_the_plan_lacks_exits_1_and_writes_nothing(tmp_path: Path) -> None:
    result = _run(tmp_path, "--plan", _plan_file(tmp_path), "--as-of", AS_OF, catalog=_catalog("redis"))

    assert result.returncode == 1
    assert result.stderr.startswith("services.yaml: services.view-balance.entry_point:")
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "state").exists()


@pytest.mark.p1
@pytest.mark.parametrize(
    ("catalog", "problem"),
    [
        (None, "No such file"),
        ("services: [\n", "line"),
        (_catalog().replace('"View balance"', '""'), "services.view-balance.name"),
    ],
    ids=["missing", "malformed", "invalid"],
)
def test_an_unusable_catalog_exits_1_and_writes_nothing(tmp_path: Path, catalog: str | None, problem: str) -> None:
    result = _run(tmp_path, "--plan", _plan_file(tmp_path), "--as-of", AS_OF, catalog=catalog)

    assert result.returncode == 1
    assert "services.yaml" in result.stderr and problem in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "state").exists()
