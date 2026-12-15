"""The command registry and each command's flags, in-process: `main(argv)` with the typed functions replaced.

Usage errors exit 2 before anything runs; the subprocess suites keep only what a real process adds.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from recoverable.cli import check, flags, probe
from recoverable.cli import main as cli
from recoverable.cli.main import main, parser

pytestmark = pytest.mark.p1

AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)


def test_the_commands_are_registered_in_help_order():
    commands = next(a for a in parser()._actions if a.dest == "command")
    assert list(commands.choices) == [
        "probe",
        "validate",
        "ledger-guard",
        "schemas",
        "discover",
        "runbooks",
        "report",
        "check",
        "slo",
        "experiment",
        "graphdb",
        "sql",
    ]


def test_starting_the_cli_loads_no_database_or_aws_client():
    code = (
        "import sys, recoverable.cli.main; print(sorted(m for m in ('duckdb', 'neo4j', 'boto3') if m in sys.modules))"
    )
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert loaded == "[]\n"


def _usage_error(argv: list[str], capsys) -> str:
    with pytest.raises(SystemExit) as raised:
        main(argv)
    assert raised.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


@pytest.fixture
def calls(monkeypatch) -> list[tuple]:
    """The arguments of each call to `check.check`, which never runs."""
    seen: list[tuple] = []
    monkeypatch.setattr(check, "check", lambda *args, **kwargs: seen.append((args, kwargs)))
    return seen


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--base-plan", "a.json"], "give both --base-graph and --head-graph, or both --base-plan and --head-plan"),
        (["--base-plan", "a.json", "--head-plan", "b.json"], "--base-plan and --head-plan need --observed"),
        (
            ["--base-graph", "a.json", "--head-graph", "b.json", "--observed", "o.json"],
            "--observed needs --base-plan and --head-plan",
        ),
        (
            ["--base-graph", "a", "--head-graph", "b", "--base-plan", "a", "--head-plan", "b", "--observed", "o"],
            "give the graphs or the plans, one pair only",
        ),
        ([], "give the graphs or the plans, one pair only"),
    ],
    ids=["one-plan", "plans-without-observed", "graphs-with-observed", "both-pairs", "neither"],
)
def test_a_wrong_mix_of_check_inputs_is_a_usage_error_that_runs_nothing(args, message, calls, capsys):
    argv = ["check", *args, "--as-of", "2026-12-07T12:00:00Z"]
    assert _usage_error(argv, capsys).endswith(f"recoverable: error: {message}\n")
    assert calls == []


def test_a_malformed_post_target_is_a_usage_error(calls, capsys):
    err = _usage_error(
        [
            "check",
            "--base-graph",
            "a",
            "--head-graph",
            "b",
            "--post-to",
            "octo/demo",
            "--as-of",
            "2026-12-07T12:00:00Z",
        ],
        capsys,
    )
    assert "OWNER/REPO#NUMBER" in err
    assert calls == []


def test_check_gets_graphs_or_plans_with_the_shared_defaults(calls):
    main(["check", "--base-graph", "a.json", "--head-graph", "b.json", "--as-of", "2026-12-07T12:00:00Z"])
    main(
        [
            "check",
            "--base-plan",
            "a",
            "--head-plan",
            "b",
            "--observed",
            "o",
            "--post-to",
            "octo/demo#7",
            "--as-of",
            "2026-12-07T12:00:00Z",
        ]
    )

    (graphs, graphs_kw), (plans, plans_kw) = calls
    assert graphs == (
        check.Graphs(Path("a.json"), Path("b.json")),
        flags.CATALOG,
        flags.LEDGER,
        AS_OF,
        None,
        Path("policies"),
    )
    assert graphs_kw == plans_kw == {"slos": flags.SLOS, "sli": flags.SLI, "cost_model": flags.COST_MODEL}
    assert Path("cost-model.yaml") == flags.COST_MODEL
    assert plans[0] == check.Plans(Path("a"), Path("b"), Path("o"))
    assert plans[4] == ("octo/demo", 7)


@pytest.mark.parametrize(
    "argv", [["check", "--base-graph", "a", "--head-graph", "b"], ["report"]], ids=["check", "report"]
)
def test_check_and_report_require_as_of_because_ad_5_fixes_it_to_a_commit_time(argv, calls, monkeypatch, capsys):
    from recoverable.cli import report

    monkeypatch.setattr(report, "report", lambda *a, **k: pytest.fail("report ran"))
    assert "the following arguments are required: --as-of" in _usage_error(argv, capsys)
    assert calls == []


def test_no_as_of_is_now_to_the_second():
    before = datetime.now(UTC).replace(microsecond=0)
    now = flags.now_or(None)
    assert before <= now <= datetime.now(UTC) and now.microsecond == 0
    assert flags.now_or(AS_OF) is AS_OF


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--catalog", "--payment"], "--payment cannot be combined with --catalog"),
        (["--duration", "3"], "--duration and --catalog-path require --catalog"),
        (["--catalog-path", "other.yaml"], "--duration and --catalog-path require --catalog"),
    ],
)
def test_probe_flag_rules_are_usage_errors(argv, message, monkeypatch, capsys):
    monkeypatch.setattr(probe, "run_probe", lambda *a, **k: pytest.fail("the probe ran"))
    monkeypatch.setattr(probe, "load_inputs", lambda **k: pytest.fail("the catalog was read"))
    assert _usage_error(["probe", "http://example.invalid", *argv], capsys).endswith(f"recoverable: error: {message}\n")


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (
            ["runbooks"],
            {"graph": flags.GRAPH, "catalog": flags.CATALOG, "ledger": flags.LEDGER, "out": flags.RUNBOOKS},
        ),
        (
            ["report", "--as-of", "2026-12-07T12:00:00Z"],
            {
                "graph": flags.GRAPH,
                "catalog": flags.CATALOG,
                "ledger": flags.LEDGER,
                "controls": flags.CONTROLS,
                "slos": flags.SLOS,
                "sli": flags.SLI,
            },
        ),
        (
            ["slo", "harvest", "--day", "2026-12-06"],
            {"slos": flags.SLOS, "out": flags.SLI, "graph": flags.GRAPH, "catalog": flags.CATALOG},
        ),
        (["sql", "coverage"], {"ledger": flags.LEDGER, "controls": flags.CONTROLS, "graph": flags.GRAPH}),
        (["discover", "--plan", "p.json"], {"catalog": flags.CATALOG, "controls": flags.CONTROLS}),
        (["graphdb", "load"], {"graph": flags.GRAPH, "catalog": flags.CATALOG}),
        (["validate"], {"path": flags.CATALOG}),
        (["probe", "http://x"], {"catalog_path": flags.CATALOG}),
    ],
    ids=["runbooks", "report", "slo-harvest", "sql", "discover", "graphdb-load", "validate", "probe"],
)
def test_every_shared_flag_defaults_to_its_one_path_in_flags(argv, expected):
    args = cli.parser().parse_args(argv)
    assert {name: getattr(args, name) for name in expected} == expected
    assert callable(args.run)
