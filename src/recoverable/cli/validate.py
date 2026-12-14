"""`recoverable validate`: check that a Business Service catalog is complete and valid."""

import argparse
from pathlib import Path

from recoverable.cli.flags import CATALOG, Commands
from recoverable.cli.inputs import load_inputs


def register(commands: Commands) -> None:
    validate = commands.add_parser("validate", help="validate a Business Service catalog")
    validate.add_argument("path", nargs="?", type=Path, default=CATALOG, help="catalog path (default: services.yaml)")
    validate.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    load_inputs(catalog=args.path)
    print(f"{args.path}: catalog is valid")
