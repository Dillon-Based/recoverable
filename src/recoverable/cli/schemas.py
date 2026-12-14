"""`recoverable schemas`: write the JSON Schemas of the models, or check the committed ones match."""

import argparse
import sys
from pathlib import Path

from recoverable.adapters.schema_files import schema_drift, write_schemas
from recoverable.cli.flags import Commands
from recoverable.core.schemas import schema_files


def register(commands: Commands) -> None:
    schemas = commands.add_parser("schemas", help="generate the JSON Schemas into schemas/")
    schemas.add_argument("--check", action="store_true", help="fail if a committed schema is missing or differs")
    schemas.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    schemas(args.check)


def schemas(check: bool, directory: Path = Path("schemas")) -> None:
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
