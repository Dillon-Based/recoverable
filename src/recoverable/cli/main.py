"""Command-line entry point: the registry of commands.

Each command module owns its subparser, flags, flag rules and the step from the parsed flags to its typed
function (`register` sets `run`). This module only lists them, in `--help` order, and turns CommandFailed
into exit 1. Flag rules call `error` on the parser built here, so every usage error reads `recoverable: error:`.
"""

import argparse
import sys

from recoverable.cli import (
    check,
    discover,
    experiment,
    forecast,
    graphdb,
    ledger_guard,
    probe,
    report,
    runbooks,
    schemas,
    slo,
    sql,
    validate,
)
from recoverable.cli.errors import CommandFailed

COMMANDS = (
    probe,
    validate,
    ledger_guard,
    schemas,
    discover,
    runbooks,
    report,
    check,
    forecast,
    slo,
    experiment,
    graphdb,
    sql,
)


def parser() -> argparse.ArgumentParser:
    """The `recoverable` parser with every command registered."""
    root = argparse.ArgumentParser(prog="recoverable")
    commands = root.add_subparsers(dest="command", required=True)
    for command in COMMANDS:
        command.register(commands)
    return root


def main(argv: list[str] | None = None) -> None:
    root = parser()
    args = root.parse_args(argv)
    try:
        args.run(args, root)
    except CommandFailed as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from None
