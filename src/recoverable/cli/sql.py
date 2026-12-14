"""The SQL wiring: runs a saved query over the Evidence Ledger files, the Control Map and the graph file, and prints a table.

The DuckDB adapter is imported only when a query runs, so registering the command costs every other command nothing.
"""

import argparse
from datetime import UTC, datetime
from pathlib import Path

from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed
from recoverable.cli.inputs import load_inputs

QUERIES = Path("sql/queries")


def sql(name: str, ledger: Path, as_of: datetime, controls: Path, graph: Path) -> None:
    """Print the rows of the saved query `name`; exit 1 if the name, the query, the Control Map, the ledger or a graph file it reads is unusable."""
    from recoverable.adapters.ledger_sql import LedgerSqlError, query_ledger

    # Looked up among the files, so a name with a path in it is just unknown.
    known = {path.stem: path for path in QUERIES.glob("*.sql")}
    if name not in known:
        raise CommandFailed(
            "sql", f"unknown query {name!r}; known queries: {', '.join(sorted(known)) or f'none in {QUERIES}'}"
        )
    path = known[name]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CommandFailed(path, exc) from exc
    control_map = load_inputs(controls=controls).control_map
    allowlisted = [control for framework in control_map.frameworks for control in framework.allowlist]
    try:
        columns, rows = query_ledger(ledger, text, as_of=as_of, controls=allowlisted, graph=graph)
    except LedgerSqlError as exc:
        raise CommandFailed("sql", exc) from exc
    _print_table(columns, [[_cell(value) for value in row] for row in rows])


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return str(value)


def _print_table(columns: list[str], rows: list[list[str]]) -> None:
    table = [columns, *rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(columns))]
    for row in table:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip())


def register(commands: flags.Commands) -> None:
    sql = commands.add_parser(
        "sql", help="run a saved query from sql/queries over the Evidence Ledger and print a table"
    )
    sql.add_argument("name", help="the query file's name without .sql")
    flags.add_as_of(sql)
    flags.add_ledger(sql, help="Evidence Ledger directory (default: evidence/ledger)")
    flags.add_controls(sql)
    flags.add_graph(sql, help="graph path, for a query that reads it (default: state/graph.json)")
    sql.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    sql(args.name, args.ledger, flags.now_or(args.as_of), args.controls, args.graph)
