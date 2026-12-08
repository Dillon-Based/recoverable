"""Command-line entry point."""
import argparse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
import sys

import yaml

from recoverable.adapters.catalog import load_catalog
from recoverable.core.catalog import validate_catalog

from recoverable.adapters.probes.http import payment_probe_once, probe_once, run_probe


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
    validate = commands.add_parser("validate", help="validate a Business Service catalog")
    validate.add_argument("path", nargs="?", type=Path, default=Path("services.yaml"), help="catalog path (default: services.yaml)")
    args = parser.parse_args()
    if args.command == "validate":
        try:
            data = load_catalog(args.path)
        except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
            print(f"{args.path}: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        errors = validate_catalog(data)
        if errors:
            for error in errors:
                print(f"{args.path}: {error}", file=sys.stderr)
            raise SystemExit(1)
        print(f"{args.path}: catalog is valid")
    if args.command == "probe":
        try:
            run_probe(
                args.target,
                probe=stamped(payment_probe_once if args.payment else probe_once),
                report=lambda line: print(line, flush=True),
            )
        except KeyboardInterrupt:
            pass
