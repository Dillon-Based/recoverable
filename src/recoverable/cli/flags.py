"""The flags commands share, each with its one default path, and the parsers for flag values.

A command module adds the shared flags it reads with these functions; the typed command
functions take every path as a required argument, so a default is stated only here.
"""

import argparse
import re
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from recoverable.core.model.types import UtcDatetime

CATALOG = Path("services.yaml")
GRAPH = Path("state/graph.json")
LEDGER = Path("evidence/ledger")
CONTROLS = Path("controls")
SLOS = Path("slo/slos.yaml")
SLI = Path("slo/sli")
RUNBOOK_TEMPLATES = Path("templates/runbook")
RUNBOOKS = Path("runbooks")
BASE = Path()
FALLBACK = Path("what-if/redis-fallback-forecast.json")

_MOST_MINUTES = 5_256_000  # ten years, which keeps the window's start a real date
_UNTESTED = "Evidence Ledger directory; a missing one means all Untested (default: evidence/ledger)"


def rfc_3339(value: str) -> datetime:
    try:
        return TypeAdapter(UtcDatetime).validate_python(value)
    except ValidationError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a UTC RFC 3339 timestamp with Z") from None


def pull_request(value: str) -> tuple[str, int]:
    match = re.fullmatch(r"([\w.-]+/[\w.-]+)#([1-9][0-9]*)", value)
    if not match:
        raise argparse.ArgumentTypeError(f"{value!r} is not OWNER/REPO#NUMBER")
    return match[1], int(match[2])


def day(value: str) -> date:
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"{value!r} is not a YYYY-MM-DD day")


def minutes(value: str) -> int:
    if not value.isdecimal() or not 1 <= int(value) <= _MOST_MINUTES:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of minutes from 1 to {_MOST_MINUTES}")
    return int(value)


def now_or(as_of: datetime | None) -> datetime:
    """`--as-of`, or the current UTC time to the second when it was not given."""
    return as_of or datetime.now(UTC).replace(microsecond=0)


def add_catalog(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--catalog", type=Path, default=CATALOG, help="catalog path (default: services.yaml)")


def add_graph(parser: argparse.ArgumentParser, help: str = "graph path (default: state/graph.json)") -> None:
    parser.add_argument("--graph", type=Path, default=GRAPH, help=help)


def add_ledger(parser: argparse.ArgumentParser, help: str = _UNTESTED) -> None:
    parser.add_argument("--ledger", type=Path, default=LEDGER, help=help)


def add_controls(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--controls", type=Path, default=CONTROLS, help="Control Map directory (default: controls)")


def add_fallback(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--fallback",
        type=Path,
        default=FALLBACK,
        help="with- and without-fallback comparison written by `forecast --what-if`; a missing one means none "
        "(default: what-if/redis-fallback-forecast.json)",
    )


def add_slos(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--slos", type=Path, default=SLOS, help="SLO file (default: slo/slos.yaml)")


def add_sli(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sli", type=Path, default=SLI, help="SLI points directory; a missing one means no points (default: slo/sli)"
    )


def add_base(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--base",
        type=Path,
        default=BASE,
        help="checkout of the base commit: the Evidence Ledger, Policies, SLOs, SLI points, cost model, observed "
        "edges and base Catalog that judge the change are read from it (default: .)",
    )


def add_as_of(parser: argparse.ArgumentParser, *, required: bool = False) -> None:
    """`--as-of`; required where AD-5 fixes it to a commit time, else defaulting to now through `now_or`."""
    if required:
        parser.add_argument("--as-of", type=rfc_3339, required=True, help="UTC RFC 3339 time with Z")
    else:
        parser.add_argument("--as-of", type=rfc_3339, help="UTC RFC 3339 time with Z (default: now)")


Commands = argparse._SubParsersAction  # what `add_subparsers` returns; each command module's `register` takes it
