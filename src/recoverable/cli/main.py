"""Command-line entry point."""
import argparse
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
import sys

import yaml
from pydantic import TypeAdapter, ValidationError

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.ledger_guard import LedgerGuardError, violations_since
from recoverable.adapters.schema_files import schema_drift, write_schemas
from recoverable.adapters.terraform import read_plan
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.catalog import business_services, validate_catalog
from recoverable.core.graph import EntryPointNotFound, build, concentration_risks
from recoverable.core.model.types import UtcDatetime
from recoverable.core.schemas import schema_files

from recoverable.adapters.probes.http import payment_probe_once, probe_once, run_probe, run_catalog_probes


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


def _valid_catalog(path: Path) -> dict:
    """The parsed catalog at `path`; otherwise say why on stderr and exit 1."""
    try:
        data = load_catalog(path)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        print(f"{path}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    errors = validate_catalog(data)
    if errors:
        for error in errors:
            print(f"{path}: {error}", file=sys.stderr)
        raise SystemExit(1)
    return data


def _discover(plan: Path, catalog: Path, as_of: datetime | None, output: Path = Path("state/graph.json")) -> None:
    # The run's start time (AD-5), taken before any input is read.
    as_of = as_of or datetime.now(UTC).replace(microsecond=0)
    services = business_services(_valid_catalog(catalog))
    try:
        graph = build(read_plan(plan), "plan", as_of, services)
    except EntryPointNotFound as exc:
        print(f"{catalog}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    except (OSError, ValueError) as exc:
        print(f"{plan}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(canonical_json_bytes(graph.model_dump(mode="json", by_alias=True)))
    except OSError as exc:
        print(f"{output}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    print(
        f"{output}: {len(graph.components)} Components, {len(graph.edges)} edges, "
        f"{len(graph.dependencies)} Dependencies, "
        f"Concentration Risks: {', '.join(concentration_risks(graph)) or 'none'}"
    )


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
    validate.add_argument("path", nargs="?", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)")
    guard = commands.add_parser("ledger-guard", help="check before pushing that ledger and SLI files were only added")
    guard.add_argument("--base", required=True, help="the commit the push goes on top of, for example origin/main")
    schemas = commands.add_parser("schemas", help="generate the JSON Schemas into schemas/")
    schemas.add_argument("--check", action="store_true", help="fail if a committed schema is missing or differs")
    discover = commands.add_parser("discover", help="write state/graph.json from a Terraform plan")
    discover.add_argument("--plan", required=True, type=Path, help="`terraform show -json` output of a plan")
    discover.add_argument("--catalog", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)")
    discover.add_argument("--as-of", type=_rfc_3339, help="UTC RFC 3339 time with Z (default: now)")
    args = parser.parse_args()
    if args.command == "discover":
        _discover(args.plan, args.catalog, args.as_of)
    if args.command == "ledger-guard":
        _ledger_guard(args.base)
    if args.command == "schemas":
        _schemas(args.check)
    if args.command == "validate":
        _valid_catalog(args.path)
        print(f"{args.path}: catalog is valid")
    if args.command == "probe":
        if args.catalog:
            if args.payment:
                parser.error("--payment cannot be combined with --catalog")
            try:
                catalog = load_catalog(args.catalog_path)
                run_catalog_probes(args.target, catalog, duration=args.duration, retain=False,
                                   report=lambda service, observation: print(json.dumps({"service": service, **observation}), flush=True))
            except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
                print(f"{args.catalog_path}: {exc}", file=sys.stderr)
                raise SystemExit(1) from None
            except KeyboardInterrupt:
                pass
            return
        if args.duration is not None or args.catalog_path != Path("services.yaml"):
            parser.error("--duration and --catalog-path require --catalog")
        try:
            run_probe(
                args.target,
                probe=stamped(payment_probe_once if args.payment else probe_once),
                report=lambda line: print(line, flush=True),
            )
        except KeyboardInterrupt:
            pass
