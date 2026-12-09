"""`recoverable discover --plan`: the file it writes, exit codes and messages."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from botocore.exceptions import NoCredentialsError

from recoverable.cli import discover
from tests.builders import PROBE_TIMEOUT_S, STARTING_IMPACT_TOLERANCE_S
from tests.support import otlp, plans

AS_OF = "2026-12-08T00:00:00Z"
COMMITTED_CATALOG = Path(__file__).resolve().parents[2] / "services.yaml"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/discovery"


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
    assert document["unmapped_peers"] == []
    assert not (tmp_path / "state/observed.json").exists()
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


def _discover_fixtures(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(
        cwd, "--plan", str(FIXTURES / "plan.json"), "--catalog", str(COMMITTED_CATALOG), "--as-of", AS_OF, *args,
        catalog=None,
    )


@pytest.mark.p0
def test_the_traced_estate_equals_the_expected_graph_and_rebuilds_from_observed_json(tmp_path: Path) -> None:
    graph = tmp_path / "state/graph.json"
    observed = tmp_path / "state/observed.json"

    traced = _discover_fixtures(tmp_path, "--traces", str(FIXTURES / "traces"))

    assert traced.returncode == 0, traced.stderr
    assert graph.read_bytes() == (FIXTURES / "graph.json").read_bytes()
    document = json.loads(graph.read_bytes())
    assert [(e["from"], e["to"]) for e in document["edges"] if e["hidden_coupling"]] == [("payments-svc", "postgres")]
    assert "ssm.us-east-1.amazonaws.com" not in [c["id"] for c in document["components"]]
    assert (
        "hidden couplings: payments-svc -> postgres; "
        "unmapped peers: payments-svc -> ssm.us-east-1.amazonaws.com"
    ) in traced.stdout

    saved = observed.read_bytes()
    written_at = observed.stat().st_mtime_ns
    graph.unlink()
    rebuilt = _discover_fixtures(tmp_path, "--observed", str(observed))

    assert rebuilt.returncode == 0, rebuilt.stderr
    assert graph.read_bytes() == (FIXTURES / "graph.json").read_bytes()
    assert (observed.read_bytes(), observed.stat().st_mtime_ns) == (saved, written_at)


@pytest.mark.p1
def test_traces_and_observed_together_are_a_usage_error(tmp_path: Path) -> None:
    result = _discover_fixtures(tmp_path, "--traces", str(FIXTURES / "traces"), "--observed", "observed.json")

    assert result.returncode == 2
    assert "not allowed with" in result.stderr
    assert not (tmp_path / "state").exists()


@pytest.mark.p1
@pytest.mark.parametrize("minutes", ["0", "-5", "1.5", "soon", "999999999999"])
def test_a_bad_trace_window_is_a_usage_error(tmp_path: Path, minutes: str) -> None:
    result = _discover_fixtures(tmp_path, "--traces", str(FIXTURES / "traces"), f"--trace-window={minutes}")

    assert result.returncode == 2
    assert "--trace-window" in result.stderr
    assert not (tmp_path / "state").exists()


def _keeps_the_last_observations(cwd: Path, *args: str) -> str:
    """Run `discover` over earlier output, check it fails and changes nothing, and return stderr."""
    state = cwd / "state"
    state.mkdir()
    (state / "observed.json").write_text("good", encoding="utf-8")

    result = _discover_fixtures(cwd, *args)

    assert result.returncode == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert [p.name for p in state.iterdir()] == ["observed.json"]
    assert (state / "observed.json").read_text(encoding="utf-8") == "good"
    return result.stderr


@pytest.mark.p1
def test_the_trace_window_decides_which_traces_count(tmp_path: Path) -> None:
    # The fixture spans start 5 minutes before AS_OF.
    traces = str(FIXTURES / "traces")

    stderr = _keeps_the_last_observations(tmp_path, "--traces", traces, "--trace-window", "4")

    assert stderr == f"{traces}: no calls (CLIENT spans) start in the 4 minutes before {AS_OF}\n"
    assert _discover_fixtures(tmp_path, "--traces", traces, "--trace-window", "5").returncode == 0


@pytest.mark.p1
def test_an_empty_trace_directory_keeps_the_last_observations(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()

    stderr = _keeps_the_last_observations(tmp_path, "--traces", "empty")

    assert stderr.startswith("empty: no calls (CLIENT spans) start in the 15 minutes")


@pytest.mark.p1
def test_traces_need_a_plan_with_a_known_peer_table(tmp_path: Path) -> None:
    stderr = _keeps_the_last_observations(
        tmp_path, "--plan", str(plans.COMMITTED_PLAN), "--traces", str(FIXTURES / "traces")
    )

    assert stderr.startswith(f"{plans.COMMITTED_PLAN}: output data_peer_components")


_BAD_OBSERVED = json.dumps(
    {"schema_version": 1, "as_of": AS_OF, "edges": [{"from": "API", "to": "redis"}], "unmapped_peers": []}
)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("flag", "content", "problem"),
    [
        ("--traces", None, "not a directory"),
        ("--traces", "{", "not JSON"),
        ("--traces", json.dumps(otlp.export("api")["resourceSpans"]), "not an OTLP JSON trace export"),
        ("--observed", None, "No such file"),
        ("--observed", "{", "Invalid JSON"),
        ("--observed", _BAD_OBSERVED, "edges.0.from"),
    ],
    ids=["no-traces", "bad-json", "non-otlp", "no-observed", "observed-bad-json", "observed-bad-id"],
)
def test_unusable_observations_exit_1_and_write_nothing(
    tmp_path: Path, flag: str, content: str | None, problem: str
) -> None:
    source = tmp_path / "source"
    if content is not None:
        if flag == "--traces":
            source.mkdir()
            (source / "x.json").write_text(content, encoding="utf-8")
        else:
            source.write_text(content, encoding="utf-8")

    stderr = _keeps_the_last_observations(tmp_path, flag, str(source))

    assert stderr.startswith(f"{source}: ") and problem in stderr


@pytest.mark.p1
def test_a_bucket_error_names_the_source_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def denied(*args: object, **kwargs: object) -> object:
        raise NoCredentialsError()

    monkeypatch.setattr("boto3.client", denied)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as exit_:
        discover.discover(
            FIXTURES / "plan.json", COMMITTED_CATALOG, datetime(2026, 12, 8, tzinfo=UTC),
            "s3://bucket/traces", None, 15,
        )

    assert exit_.value.code == 1
    assert capsys.readouterr().err == "s3://bucket/traces: Unable to locate credentials\n"
    assert not (tmp_path / "state").exists()
