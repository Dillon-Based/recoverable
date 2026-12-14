"""The SQL wiring: runs a saved query over the Evidence Ledger files, the Control Map and the graph file, and prints a table."""

from datetime import UTC, datetime
from pathlib import Path

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_sql import LedgerSqlError, query_ledger
from recoverable.cli.errors import CommandFailed

QUERIES = Path("sql/queries")


def sql(name: str, ledger: Path, as_of: datetime, controls: Path, graph: Path) -> None:
    """Print the rows of the saved query `name`; exit 1 if the name, the query, the Control Map, the ledger or a graph file it reads is unusable."""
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
    try:
        control_map = load_control_map(controls)
    except (OSError, UnicodeError, ValueError) as exc:
        raise CommandFailed(controls, exc) from exc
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
