"""`recoverable probe`: probe a URL once per second, or run the catalog's Probes against an origin."""

import argparse
import contextlib
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from recoverable.adapters.probes.http import payment_probe_once, probe_once, run_catalog_probes, run_probe
from recoverable.cli.flags import CATALOG, Commands
from recoverable.cli.inputs import load_inputs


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


def register(commands: Commands) -> None:
    probe = commands.add_parser("probe", help="probe a URL once per second")
    probe.add_argument("target", help="HTTP or HTTPS URL to probe")
    probe.add_argument(
        "--payment",
        action="store_true",
        help="POST a 1 cent synthetic payment instead of a GET",
    )
    probe.add_argument("--catalog", action="store_true", help="run catalog probes against the target origin")
    probe.add_argument("--catalog-path", type=Path, default=CATALOG, help="catalog path")
    probe.add_argument("--duration", type=float, help="catalog run duration in seconds")
    probe.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.catalog:
        if args.payment:
            parser.error("--payment cannot be combined with --catalog")
        catalog = load_inputs(catalog=args.catalog_path).catalog
        try:
            run_catalog_probes(
                args.target,
                catalog,
                duration=args.duration,
                retain=False,
                report=lambda service, observation: print(json.dumps({"service": service, **observation}), flush=True),
            )
        except (OSError, ValueError) as exc:
            print(f"{args.catalog_path}: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        except KeyboardInterrupt:
            pass
        return
    if args.duration is not None or args.catalog_path != CATALOG:
        parser.error("--duration and --catalog-path require --catalog")
    with contextlib.suppress(KeyboardInterrupt):
        run_probe(
            args.target,
            probe=stamped(payment_probe_once if args.payment else probe_once),
            report=lambda line: print(line, flush=True),
        )
