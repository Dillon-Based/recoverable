"""The SQL wiring: runs a saved query over the Evidence Ledger files and prints a table."""

from datetime import UTC, datetime
from pathlib import Path

from recoverable.adapters.ledger_sql import LedgerSqlError, query_ledger
from recoverable.cli.discover import _fail

QUERIES = Path("sql/queries")


def sql(name: str, ledger: Path, as_of: datetime) -> None:
    """Print the rows of the saved query `name`; exit 1 if the name, the query or the ledger is unusable."""
    # Looked up among the files, so a name with a path in it is just unknown.
    known = {path.stem: path for path in QUERIES.glob("*.sql")}
    if name not in known:
        _fail("sql", f"unknown query {name!r}; known queries: {', '.join(sorted(known)) or f'none in {QUERIES}'}")
    path = known[name]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _fail(path, exc)
    try:
        columns, rows = query_ledger(ledger, text, as_of=as_of)
    except LedgerSqlError as exc:
        _fail("sql", exc)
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
