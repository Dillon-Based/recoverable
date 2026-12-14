"""Command-line entry point."""

import argparse
import contextlib
import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import yaml
from pydantic import TypeAdapter, ValidationError

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.ledger_guard import LedgerGuardError, violations_since
from recoverable.adapters.probes.http import payment_probe_once, probe_once, run_catalog_probes, run_probe
from recoverable.adapters.schema_files import schema_drift, write_schemas
from recoverable.cli.check import check as run_check
from recoverable.cli.discover import discover as run_discovery
from recoverable.cli.errors import CommandFailed
from recoverable.cli.inputs import load_inputs
from recoverable.cli.report import report as run_report
from recoverable.cli.runbooks import runbooks as run_runbooks
from recoverable.core.model.types import UtcDatetime
from recoverable.core.schemas import schema_files

_MOST_MINUTES = 5_256_000  # ten years, which keeps the window's start a real date


def stamped(
    probe: Callable[[str], tuple[bool, str]],
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[str], tuple[bool, str]]:
    """Lead each detail with the UTC time its request started."""

    def run(target: str) -> tuple[bool, str]:
        started = now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        ok, detail = probe(target)
        return ok, f"{started} {detail}"

    return run


def _ledger_guard(base: str) -> None:
    """Exit 0: only additions. Exit 1: an existing file changed. Exit 2: could not check."""
    try:
        violations = violations_since(Path.cwd(), base)
    except (LedgerGuardError, OSError) as exc:
        print(f"ledger-guard: cannot check: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    if violations:
        print("ledger-guard: ledger and SLI files are append-only; do not push:", file=sys.stderr)
        for line in violations:
            print(line, file=sys.stderr)
        raise SystemExit(1)
    print(f"ledger-guard: no existing ledger or SLI file changed since {base}")


def _schemas(check: bool, directory: Path = Path("schemas")) -> None:
    try:
        if not check:
            for path in write_schemas(directory, schema_files()):
                print(f"{path}: written")
            return
        drift = schema_drift(directory, schema_files())
    except OSError as exc:
        print(f"{directory}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    if drift:
        for line in drift:
            print(f"{line}; run `recoverable schemas` and commit the result", file=sys.stderr)
        raise SystemExit(1)
    print(f"{directory}: schemas match the models")


def _rfc_3339(value: str) -> datetime:
    try:
        return TypeAdapter(UtcDatetime).validate_python(value)
    except ValidationError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a UTC RFC 3339 timestamp with Z") from None


def _pull_request(value: str) -> tuple[str, int]:
    match = re.fullmatch(r"([\w.-]+/[\w.-]+)#([1-9][0-9]*)", value)
    if not match:
        raise argparse.ArgumentTypeError(f"{value!r} is not OWNER/REPO#NUMBER")
    return match[1], int(match[2])


def _day(value: str) -> date:
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"{value!r} is not a YYYY-MM-DD day")


def _minutes(value: str) -> int:
    if not value.isdecimal() or not 1 <= int(value) <= _MOST_MINUTES:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of minutes from 1 to {_MOST_MINUTES}")
    return int(value)


def main() -> None:
    parser = argparse.ArgumentParser(prog="recoverable")
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser("probe", help="probe a URL once per second")
    probe.add_argument("target", help="HTTP or HTTPS URL to probe")
    probe.add_argument(
        "--payment",
        action="store_true",
        help="POST a 1 cent synthetic payment instead of a GET",
    )
    probe.add_argument("--catalog", action="store_true", help="run catalog probes against the target origin")
    probe.add_argument("--catalog-path", type=Path, default=Path("services.yaml"), help="catalog path")
    probe.add_argument("--duration", type=float, help="catalog run duration in seconds")
    validate = commands.add_parser("validate", help="validate a Business Service catalog")
    validate.add_argument(
        "path", nargs="?", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    guard = commands.add_parser("ledger-guard", help="check before pushing that ledger and SLI files were only added")
    guard.add_argument("--base", required=True, help="the commit the push goes on top of, for example origin/main")
    schemas = commands.add_parser("schemas", help="generate the JSON Schemas into schemas/")
    schemas.add_argument("--check", action="store_true", help="fail if a committed schema is missing or differs")
    discover = commands.add_parser(
        "discover", help="write state/graph.json from a Terraform plan, or from the deployed estate"
    )
    discover.add_argument("--plan", required=True, type=Path, help="`terraform show -json` output of a plan")
    discover.add_argument(
        "--state",
        type=Path,
        help="`terraform show -json` output of the deployed state; needs --traces and appends a Discovery Record",
    )
    discover.add_argument(
        "--controls", type=Path, default=Path("controls"), help="Control Map directory (default: controls)"
    )
    discover.add_argument(
        "--exclusions",
        type=Path,
        default=Path("unmanaged-exclusions.yaml"),
        help="Unmanaged Resource exclusion list (default: unmanaged-exclusions.yaml)",
    )
    discover.add_argument(
        "--resources",
        type=Path,
        help="a saved JSON list of {arn, type, tags}, instead of Resource Explorer; needs --state",
    )
    discover.add_argument(
        "--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    discover.add_argument("--as-of", type=_rfc_3339, help="UTC RFC 3339 time with Z (default: now)")
    observations = discover.add_mutually_exclusive_group()
    observations.add_argument(
        "--traces", help="OTLP JSON directory or s3://bucket/prefix; also writes state/observed.json"
    )
    observations.add_argument("--observed", type=Path, help="a saved observed.json, instead of traces")
    discover.add_argument(
        "--trace-window",
        type=_minutes,
        default=15,
        metavar="MINUTES",
        help="how far before --as-of a call may start (default: 15)",
    )
    runbooks = commands.add_parser("runbooks", help="write one Runbook per Business Service from state/graph.json")
    runbooks.add_argument(
        "--graph", type=Path, default=Path("state/graph.json"), help="graph path (default: state/graph.json)"
    )
    runbooks.add_argument(
        "--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    runbooks.add_argument("--as-of", type=_rfc_3339, help="UTC RFC 3339 time with Z (default: now)")
    runbooks.add_argument(
        "--ledger",
        type=Path,
        default=Path("evidence/ledger"),
        help="Evidence Ledger directory; a missing one means all Untested (default: evidence/ledger)",
    )
    runbooks.add_argument(
        "--base-graph", type=Path, help="print each Runbook's diff from this graph to --graph and write no files"
    )
    runbooks.add_argument("--out", type=Path, default=Path("runbooks"), help="output directory (default: runbooks)")
    report = commands.add_parser("report", help="write site/data/site-data.json and the report page site/index.html")
    report.add_argument(
        "--graph", type=Path, default=Path("state/graph.json"), help="graph path (default: state/graph.json)"
    )
    report.add_argument(
        "--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    report.add_argument(
        "--ledger",
        type=Path,
        default=Path("evidence/ledger"),
        help="Evidence Ledger directory; a missing one means all Untested (default: evidence/ledger)",
    )
    report.add_argument(
        "--controls", type=Path, default=Path("controls"), help="Control Map directory (default: controls)"
    )
    report.add_argument("--slos", type=Path, default=Path("slo/slos.yaml"), help="SLO file (default: slo/slos.yaml)")
    report.add_argument(
        "--sli",
        type=Path,
        default=Path("slo/sli"),
        help="SLI points directory; a missing one means no points (default: slo/sli)",
    )
    report.add_argument("--as-of", type=_rfc_3339, help="UTC RFC 3339 time with Z (default: now)")
    report.add_argument(
        "--templates",
        type=Path,
        default=Path("templates/report"),
        help="report template directory (default: templates/report)",
    )
    report.add_argument("--out", type=Path, default=Path("site"), help="output directory (default: site)")
    check = commands.add_parser(
        "check", help="print the Resilience Check comment for a change from a base to a head graph"
    )
    check.add_argument("--base-graph", type=Path, help="graph.json before the change")
    check.add_argument("--head-graph", type=Path, help="graph.json with the change")
    check.add_argument(
        "--base-plan",
        type=Path,
        help="`terraform show -json` of the base plan (empty state, no refresh), instead of --base-graph",
    )
    check.add_argument(
        "--head-plan", type=Path, help="`terraform show -json` of the head plan, instead of --head-graph"
    )
    check.add_argument("--observed", type=Path, help="observed.json of the base commit; needed with the plans")
    check.add_argument(
        "--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    check.add_argument(
        "--ledger",
        type=Path,
        default=Path("evidence/ledger"),
        help="Evidence Ledger directory; a missing one means all Untested (default: evidence/ledger)",
    )
    check.add_argument(
        "--policies",
        type=Path,
        default=Path("policies"),
        help="directory of Rego Policies run with Conftest (default: policies)",
    )
    check.add_argument("--slos", type=Path, default=Path("slo/slos.yaml"), help="SLO file (default: slo/slos.yaml)")
    check.add_argument(
        "--sli",
        type=Path,
        default=Path("slo/sli"),
        help="SLI points directory; a missing one means no points (default: slo/sli)",
    )
    check.add_argument("--as-of", type=_rfc_3339, help="UTC RFC 3339 time with Z (default: now)")
    check.add_argument(
        "--post-to",
        type=_pull_request,
        metavar="OWNER/REPO#N",
        help="also create or update the one comment on this pull request; needs GITHUB_TOKEN (API root: GITHUB_API_URL)",
    )
    slo = commands.add_parser("slo", help="pipeline SLO commands")
    slo_commands = slo.add_subparsers(dest="slo_command", required=True)
    harvest = slo_commands.add_parser(
        "harvest", help="write slo/sli/DAY.jsonl from the day's completed resilience-check runs"
    )
    harvest.add_argument("--day", required=True, type=_day, help="the UTC day, YYYY-MM-DD")
    harvest.add_argument("--repo", help="OWNER/REPO (default: GITHUB_REPOSITORY)")
    harvest.add_argument("--slos", type=Path, default=Path("slo/slos.yaml"), help="SLO file (default: slo/slos.yaml)")
    harvest.add_argument("--out", type=Path, default=Path("slo/sli"), help="output directory (default: slo/sli)")
    harvest.add_argument(
        "--graph", type=Path, default=Path("state/graph.json"), help="graph path (default: state/graph.json)"
    )
    harvest.add_argument(
        "--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    harvest.add_argument(
        "--ledger",
        type=Path,
        default=Path("evidence/ledger"),
        help="Evidence Ledger directory; a missing one means all Untested (default: evidence/ledger)",
    )
    experiment = commands.add_parser(
        "experiment", help="run one Experiment against the deployed estate and refresh its Runbooks"
    )
    experiment.add_argument("component", help="the Component to disrupt")
    experiment.add_argument(
        "--variant", help="an experiments.yaml entry other than COMPONENT whose target is COMPONENT"
    )
    graphdb = commands.add_parser("graphdb", help="load graph.json and the catalog into Neo4j and query them")
    graphdb_commands = graphdb.add_subparsers(dest="graphdb_command", required=True)
    uri_help = "Neo4j bolt URI (default: bolt://127.0.0.1:7687)"
    graphdb_load = graphdb_commands.add_parser("load", help="clear the database and load the graph and the catalog")
    graphdb_load.add_argument(
        "--graph", type=Path, default=Path("state/graph.json"), help="graph path (default: state/graph.json)"
    )
    graphdb_load.add_argument(
        "--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)"
    )
    graphdb_load.add_argument("--uri", default="bolt://127.0.0.1:7687", help=uri_help)
    graphdb_query = graphdb_commands.add_parser("query", help="run a named query").add_subparsers(
        dest="query", required=True
    )
    graphdb_blast = graphdb_query.add_parser("blast-radius", help="the Business Services that depend on a Component")
    graphdb_blast.add_argument("--component", required=True, help="the Component id")
    graphdb_critical = graphdb_query.add_parser(
        "critical-dependencies", help="every Component a Business Service depends on, and whether critically"
    )
    graphdb_critical.add_argument("--business-service", required=True, help="the Business Service id")
    graphdb_risks = graphdb_query.add_parser(
        "concentration-risks", help="the Components two or more Business Services critically depend on"
    )
    for query_parser in (graphdb_blast, graphdb_critical, graphdb_risks):
        query_parser.add_argument(
            "--queries", type=Path, default=Path("graphdb/queries"), help="query directory (default: graphdb/queries)"
        )
        query_parser.add_argument("--uri", default="bolt://127.0.0.1:7687", help=uri_help)
    sql = commands.add_parser(
        "sql", help="run a saved query from sql/queries over the Evidence Ledger and print a table"
    )
    sql.add_argument("name", help="the query file's name without .sql")
    sql.add_argument("--as-of", type=_rfc_3339, help="UTC RFC 3339 time with Z (default: now)")
    sql.add_argument(
        "--ledger",
        type=Path,
        default=Path("evidence/ledger"),
        help="Evidence Ledger directory (default: evidence/ledger)",
    )
    sql.add_argument(
        "--controls", type=Path, default=Path("controls"), help="Control Map directory (default: controls)"
    )
    sql.add_argument(
        "--graph",
        type=Path,
        default=Path("state/graph.json"),
        help="graph path, for a query that reads it (default: state/graph.json)",
    )
    args = parser.parse_args()
    try:
        _dispatch(parser, args)
    except CommandFailed as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from None


def _dispatch(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.command == "sql":
        from recoverable.cli.sql import sql as run_sql

        run_sql(
            args.name, args.ledger, args.as_of or datetime.now(UTC).replace(microsecond=0), args.controls, args.graph
        )
    if args.command == "graphdb":
        from recoverable.cli import graphdb as graphdb_wiring

        if args.graphdb_command == "load":
            graphdb_wiring.load(args.graph, args.catalog, args.uri)
        elif args.query == "blast-radius":
            graphdb_wiring.blast_radius(args.component, args.queries, args.uri)
        elif args.query == "critical-dependencies":
            graphdb_wiring.critical_dependencies(args.business_service, args.queries, args.uri)
        else:
            graphdb_wiring.concentration_risks(args.queries, args.uri)
    if args.command == "slo":
        from recoverable.cli.slo import harvest as run_harvest

        run_harvest(args.day, args.repo, args.slos, args.out, args.graph, args.catalog, args.ledger)
    if args.command == "experiment":
        from recoverable.cli.experiment import experiment as run_experiment_command

        run_experiment_command(args.component, args.variant)
    if args.command == "runbooks":
        run_runbooks(
            args.graph,
            args.catalog,
            args.as_of or datetime.now(UTC).replace(microsecond=0),
            args.out,
            ledger=args.ledger,
            base_graph=args.base_graph,
        )
    if args.command == "report":
        run_report(
            args.graph,
            args.catalog,
            args.as_of or datetime.now(UTC).replace(microsecond=0),
            args.out,
            templates=args.templates,
            ledger=args.ledger,
            controls=args.controls,
            slos=args.slos,
            sli=args.sli,
        )
    if args.command == "check":
        if (args.base_graph is None) != (args.head_graph is None) or (args.base_plan is None) != (
            args.head_plan is None
        ):
            parser.error("give both --base-graph and --head-graph, or both --base-plan and --head-plan")
        if (args.base_graph is None) == (args.base_plan is None):
            parser.error("give the graphs or the plans, one pair only")
        if args.base_plan is not None and args.observed is None:
            parser.error("--base-plan and --head-plan need --observed")
        if args.base_plan is None and args.observed is not None:
            parser.error("--observed needs --base-plan and --head-plan")
        run_check(
            args.base_graph,
            args.head_graph,
            args.catalog,
            args.ledger,
            args.as_of or datetime.now(UTC).replace(microsecond=0),
            args.base_plan,
            args.head_plan,
            args.observed,
            args.post_to,
            args.policies,
            slos=args.slos,
            sli=args.sli,
        )
    if args.command == "discover":
        if args.state is not None and args.traces is None:
            parser.error("--state needs --traces: a live run records what it observed")
        if args.resources is not None and args.state is None:
            parser.error("--resources needs --state: only a live run lists Unmanaged Resources")
        run_discovery(
            args.plan,
            args.catalog,
            args.as_of,
            args.traces,
            args.observed,
            args.trace_window,
            args.state,
            args.controls,
            args.exclusions,
            args.resources,
        )
    if args.command == "ledger-guard":
        _ledger_guard(args.base)
    if args.command == "schemas":
        _schemas(args.check)
    if args.command == "validate":
        load_inputs(catalog=args.path)
        print(f"{args.path}: catalog is valid")
    if args.command == "probe":
        if args.catalog:
            if args.payment:
                parser.error("--payment cannot be combined with --catalog")
            try:
                catalog = load_catalog(args.catalog_path)
                run_catalog_probes(
                    args.target,
                    catalog,
                    duration=args.duration,
                    retain=False,
                    report=lambda service, observation: print(
                        json.dumps({"service": service, **observation}), flush=True
                    ),
                )
            except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
                print(f"{args.catalog_path}: {exc}", file=sys.stderr)
                raise SystemExit(1) from None
            except KeyboardInterrupt:
                pass
            return
        if args.duration is not None or args.catalog_path != Path("services.yaml"):
            parser.error("--duration and --catalog-path require --catalog")
        with contextlib.suppress(KeyboardInterrupt):
            run_probe(
                args.target,
                probe=stamped(payment_probe_once if args.payment else probe_once),
                report=lambda line: print(line, flush=True),
            )
