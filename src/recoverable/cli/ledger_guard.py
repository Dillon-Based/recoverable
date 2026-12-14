"""`recoverable ledger-guard`: before a push, check that ledger and SLI files were only added."""

import argparse
import sys
from pathlib import Path

from recoverable.adapters.ledger_guard import LedgerGuardError, violations_since
from recoverable.cli.flags import Commands


def register(commands: Commands) -> None:
    guard = commands.add_parser("ledger-guard", help="check before pushing that ledger and SLI files were only added")
    guard.add_argument("--base", required=True, help="the commit the push goes on top of, for example origin/main")
    guard.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    ledger_guard(args.base)


def ledger_guard(base: str) -> None:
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
