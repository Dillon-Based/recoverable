"""`recoverable discover`: the files it writes, exit codes and messages."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from botocore.exceptions import NoCredentialsError

from recoverable.adapters.ledger_store import load_records
from recoverable.cli import discover
from recoverable.cli.errors import CommandFailed
from tests.builders import PROBE_TIMEOUT_S, STARTING_IMPACT_TOLERANCE_S
from tests.support import otlp, plans

AS_OF = "2026-12-08T00:00:00Z"
COMMITTED_CATALOG = Path(__file__).resolve().parents[2] / "services.yaml"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/discovery"
CONTROLS = COMMITTED_CATALOG.parent / "controls"

TRACE_WINDOW_MINUTES = 15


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
        (
            json.dumps({**plans.plan([], []), "configuration": {"root_module": {"module_calls": {"m": {}}}}}),
            "child modules",
        ),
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
@pytest.mark.covers("3.1:AC-1")
def test_the_committed_plan_becomes_the_estate_graph(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        "--plan",
        str(plans.COMMITTED_PLAN),
        "--catalog",
        str(COMMITTED_CATALOG),
        "--as-of",
        AS_OF,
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
        cwd,
        "--plan",
        str(FIXTURES / "plan.json"),
        "--catalog",
        str(COMMITTED_CATALOG),
        "--as-of",
        AS_OF,
        *args,
        catalog=None,
    )


@pytest.mark.p0
@pytest.mark.covers("3.3:AC-1", "3.3:AC-2")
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
        "hidden couplings: payments-svc -> postgres; unmapped peers: payments-svc -> ssm.us-east-1.amazonaws.com"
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

    with pytest.raises(CommandFailed) as exit_:
        discover.discover(
            FIXTURES / "plan.json",
            COMMITTED_CATALOG,
            datetime(2026, 12, 8, tzinfo=UTC),
            "s3://bucket/traces",
            None,
            TRACE_WINDOW_MINUTES,
        )

    assert str(exit_.value) == "s3://bucket/traces: Unable to locate credentials"
    assert not (tmp_path / "state").exists()


def _state_file(directory: Path, document: object | None = None) -> str:
    """The deployed state of the discovery fixtures' plan, or `document`."""
    if document is None:
        document = plans.state_of(json.loads((FIXTURES / "plan.json").read_bytes()))
    path = directory / "state.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def _offline_resources(cwd: Path, listing: object = ()) -> tuple[str, ...]:
    """Arguments that read `listing` instead of Resource Explorer, with the committed exclusion list."""
    path = cwd / "resources.json"
    path.write_text(json.dumps(listing), encoding="utf-8")
    return "--resources", str(path), "--exclusions", str(COMMITTED_CATALOG.parent / "unmanaged-exclusions.yaml")


def _discover_live(cwd: Path, *args: str, state: object | None = None) -> subprocess.CompletedProcess[str]:
    return _discover_fixtures(
        cwd,
        "--state",
        _state_file(cwd, state),
        "--controls",
        str(CONTROLS),
        *_offline_resources(cwd),
        *args,
    )


def _wrote_nothing(cwd: Path) -> bool:
    return not (cwd / "state").exists() and not (cwd / "evidence").exists()


@pytest.mark.p0
@pytest.mark.covers("3.4:AC-1", "3.4:AC-2")
def test_a_live_run_writes_the_state_graph_and_one_stamped_record(tmp_path: Path) -> None:
    result = _discover_live(tmp_path, "--traces", str(FIXTURES / "traces"))

    assert result.returncode == 0, result.stderr
    graph = (tmp_path / "state/graph.json").read_bytes()
    expected = json.loads((FIXTURES / "graph.json").read_bytes())
    assert json.loads(graph) == {**expected, "basis": "state"}
    assert (tmp_path / "state/observed.json").is_file()
    [record] = load_records(tmp_path / "evidence/ledger")
    assert "nist-csf-2.0:ID.AM" in record.controls
    assert record.recorded_at == datetime(2026, 12, 8, tzinfo=UTC)
    assert record.body.basis == "state"
    assert record.body.graph_sha256 == hashlib.sha256(graph).hexdigest()
    assert record.body.component_count == 6
    [written] = (tmp_path / "evidence/ledger").rglob("*.jsonl")
    assert f"{written.relative_to(tmp_path)}: Discovery Record" in result.stdout


@pytest.mark.p1
@pytest.mark.parametrize("observations", [(), ("--observed", "observed.json")], ids=["neither", "observed"])
def test_state_without_traces_is_a_usage_error(tmp_path: Path, observations: tuple[str, ...]) -> None:
    result = _discover_live(tmp_path, *observations)

    assert result.returncode == 2
    assert "--state needs --traces" in result.stderr
    assert _wrote_nothing(tmp_path)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("state", "problem"),
    [({"format_version": "1.0"}, "is the estate up"), (plans.two_service_plan(), "is a plan")],
    ids=["estate-down", "a-plan"],
)
def test_unusable_state_exits_1_and_writes_nothing(tmp_path: Path, state: object, problem: str) -> None:
    result = _discover_live(tmp_path, "--traces", str(FIXTURES / "traces"), state=state)

    assert result.returncode == 1
    assert result.stderr.startswith(f"{tmp_path / 'state.json'}: ") and problem in result.stderr
    assert "Traceback" not in result.stderr
    assert _wrote_nothing(tmp_path)


@pytest.mark.p1
def test_a_missing_state_file_is_named(tmp_path: Path) -> None:
    result = _discover_fixtures(tmp_path, "--state", "absent.json", "--traces", str(FIXTURES / "traces"))

    assert result.returncode == 1
    assert result.stderr.startswith("absent.json: ")
    assert _wrote_nothing(tmp_path)


@pytest.mark.p1
def test_an_unusable_control_map_exits_1_and_writes_nothing(tmp_path: Path) -> None:
    # `controls/` is not in the run's directory, so the default is missing.
    result = _discover_fixtures(
        tmp_path,
        "--state",
        _state_file(tmp_path),
        "--traces",
        str(FIXTURES / "traces"),
        *_offline_resources(tmp_path),
    )

    assert result.returncode == 1
    assert result.stderr.startswith("controls: ") and "does not exist" in result.stderr
    assert _wrote_nothing(tmp_path)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("callers", "problem"),
    [((), "no calls (CLIENT spans)"), (("payments-svc",), "no calls from entry point api")],
    ids=["no-spans", "background-calls-only"],
)
def test_an_unprobed_estate_writes_no_files_and_no_record(
    tmp_path: Path, callers: tuple[str, ...], problem: str
) -> None:
    """A deployed estate is never silent: `payments-svc` polls `card-network` on its own."""
    traces = tmp_path / "unprobed"
    traces.mkdir()
    started = datetime(2026, 12, 7, 23, 55, tzinfo=UTC)
    for caller in callers:
        call = otlp.span(started, server__address="card-network.recoverable.local")
        (traces / f"{caller}.json").write_text(json.dumps(otlp.export(caller, call)), encoding="utf-8")

    result = _discover_live(tmp_path, "--traces", str(traces))

    assert result.returncode == 1
    assert problem in result.stderr and "Traceback" not in result.stderr
    assert _wrote_nothing(tmp_path)


@pytest.mark.p1
def test_a_plan_run_writes_no_record(tmp_path: Path) -> None:
    result = _discover_fixtures(tmp_path, "--traces", str(FIXTURES / "traces"))

    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "evidence").exists()


@pytest.mark.p0
@pytest.mark.covers("3.2:AC-1", "3.4:AC-1")
def test_the_committed_plan_agrees_with_the_expected_graph(tmp_path: Path) -> None:
    """A live run is judged against the expected graph, so the real plan must not disagree with it."""
    result = _run(
        tmp_path,
        "--plan",
        str(plans.COMMITTED_PLAN),
        "--catalog",
        str(COMMITTED_CATALOG),
        "--as-of",
        AS_OF,
        catalog=None,
    )

    assert result.returncode == 0, result.stderr
    declared = json.loads((tmp_path / "state/graph.json").read_bytes())
    expected = json.loads((FIXTURES / "graph.json").read_bytes())
    assert declared["components"] == expected["components"]
    assert declared["dependencies"] == expected["dependencies"]
    assert [(e["from"], e["to"]) for e in declared["edges"]] == [
        (e["from"], e["to"]) for e in expected["edges"] if not e["hidden_coupling"]
    ]


@pytest.mark.p0
@pytest.mark.covers("3.4:AC-1")
def test_the_real_export_gives_the_expected_graph(tmp_path: Path) -> None:
    """Four traces captured from the deployed estate: a payment, a balance read and both worker polls."""
    result = _discover_fixtures(tmp_path, "--traces", str(FIXTURES / "real-export"))

    assert result.returncode == 0, result.stderr
    expected = json.loads((FIXTURES / "graph.json").read_bytes())
    # The estate traces no call outside its Components, unlike the hand-written fixtures.
    assert json.loads((tmp_path / "state/graph.json").read_bytes()) == {**expected, "unmapped_peers": []}


def _arn(name: str, kind: str = "sqs", account: str = "123456789012") -> dict[str, object]:
    return {"arn": f"arn:aws:{kind}:us-east-1:{account}:{name}", "type": f"{kind}:queue"}


@pytest.mark.p0
@pytest.mark.covers("3.5:AC-2")
def test_a_hand_made_resource_is_listed_in_the_graph_and_counted_in_the_record(tmp_path: Path) -> None:
    listing = [_arn("recoverable-console-check"), *json.loads((FIXTURES / "live-resources.json").read_bytes())]
    result = _discover_fixtures(
        tmp_path,
        "--state",
        _state_file(tmp_path),
        "--controls",
        str(CONTROLS),
        "--traces",
        str(FIXTURES / "traces"),
        *_offline_resources(tmp_path, listing),
    )

    assert result.returncode == 0, result.stderr
    graph = (tmp_path / "state/graph.json").read_bytes()
    assert json.loads(graph)["unmanaged_resources"] == [{"id": "recoverable-console-check", "type": "sqs:queue"}]
    assert b"123456789012" not in graph
    [record] = load_records(tmp_path / "evidence/ledger")
    assert record.body.unmanaged_resource_count == 1
    assert "Unmanaged Resources: sqs:queue recoverable-console-check" in result.stdout


@pytest.mark.p0
@pytest.mark.covers("3.5:AC-1")
def test_a_resource_in_state_or_excluded_is_not_listed(tmp_path: Path) -> None:
    state = plans.state_of(json.loads((FIXTURES / "plan.json").read_bytes()))
    state["values"]["root_module"]["resources"][0]["values"]["arn"] = "arn:aws:sqs:us-east-1:123456789012:in-state"
    result = _discover_fixtures(
        tmp_path,
        "--state",
        _state_file(tmp_path, state),
        "--controls",
        str(CONTROLS),
        "--traces",
        str(FIXTURES / "traces"),
        *_offline_resources(tmp_path, [_arn("in-state")]),
    )

    assert result.returncode == 0, result.stderr
    assert json.loads((tmp_path / "state/graph.json").read_bytes())["unmanaged_resources"] == []


@pytest.mark.p1
def test_unusable_resources_exit_1_and_write_nothing(tmp_path: Path) -> None:
    for resources, exclusions, source in [
        ("absent.json", None, "absent.json: "),
        (None, "absent.yaml", "absent.yaml: "),
        (None, "bad", "unmanaged-exclusions.yaml: "),
    ]:
        args = list(_offline_resources(tmp_path))
        if resources:
            args[1] = str(tmp_path / resources)
        if exclusions == "bad":
            bad = tmp_path / "unmanaged-exclusions.yaml"
            bad.write_text("exclusions: [{type: x}]", encoding="utf-8")
            args[3] = str(bad)
        elif exclusions:
            args[3] = str(tmp_path / exclusions)
        result = _discover_fixtures(
            tmp_path,
            "--state",
            _state_file(tmp_path),
            "--controls",
            str(CONTROLS),
            "--traces",
            str(FIXTURES / "traces"),
            *args,
        )

        assert result.returncode == 1 and source in result.stderr, result.stderr
        assert "Traceback" not in result.stderr
        assert _wrote_nothing(tmp_path)


@pytest.mark.p1
def test_resources_need_a_state_run(tmp_path: Path) -> None:
    result = _discover_fixtures(tmp_path, "--resources", str(tmp_path / "r.json"))

    assert result.returncode == 2
    assert "--resources needs --state" in result.stderr
    assert _wrote_nothing(tmp_path)


@pytest.mark.p1
def test_a_search_failure_names_resource_explorer_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def denied(*args: object, **kwargs: object) -> object:
        raise NoCredentialsError()

    monkeypatch.setattr("boto3.client", denied)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(CommandFailed) as exit_:
        discover.discover(
            FIXTURES / "plan.json",
            COMMITTED_CATALOG,
            datetime(2026, 12, 8, tzinfo=UTC),
            str(FIXTURES / "traces"),
            None,
            TRACE_WINDOW_MINUTES,
            Path(_state_file(tmp_path)),
            CONTROLS,
            COMMITTED_CATALOG.parent / "unmanaged-exclusions.yaml",
            None,
        )

    assert str(exit_.value) == "Resource Explorer: Unable to locate credentials"
    assert _wrote_nothing(tmp_path)
