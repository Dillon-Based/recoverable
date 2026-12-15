"""Run SQL over the Evidence Ledger files with an in-memory DuckDB (AD-3). The only module that imports `duckdb`.

The `ledger` view has one row per ledger file, with the record's envelope and a `body` holding the fields of
all record kinds, NULL where the kind has no such field. `body.probe_timelines` is left out.

The `controls` table has one row per Control id the caller passes, in its one column `control`. It is separate
from `ledger.controls`, the ids a record is stamped with.

The session variable `graph` holds the graph file's path, for a query to give to `read_json`. The file is not
read here, so a query that does not use it runs whatever the path holds.
"""

from __future__ import annotations

import glob
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

# Spelled out so the view's types do not depend on which records are in the folder.
_RESULT = (
    "STRUCT(business_service VARCHAR, component VARCHAR, disruption_duration_s DOUBLE, "
    "impact_tolerance_s DOUBLE, aborted BOOLEAN, passed BOOLEAN)"
)
_BODY = (
    "STRUCT(basis VARCHAR, as_of TIMESTAMPTZ, graph_sha256 VARCHAR, component_count BIGINT, "
    "unmanaged_resource_count BIGINT, target_component VARCHAR, fault_type VARCHAR, mechanism VARCHAR, "
    f"started_at TIMESTAMPTZ, ended_at TIMESTAMPTZ, aborted BOOLEAN, results {_RESULT}[], "
    "pr BIGINT, base_commit VARCHAR, merge_commit VARCHAR, checked_head VARCHAR, labels VARCHAR[], "
    "input_versions MAP(VARCHAR, VARCHAR), forecast JSON)"
)
_COLUMNS = {
    "schema_version": "INTEGER",
    "record_id": "VARCHAR",
    "kind": "VARCHAR",
    "recorded_at": "TIMESTAMPTZ",
    "run_id": "VARCHAR",
    "controls": "VARCHAR[]",
    "control_map_version": "VARCHAR",
    "body": _BODY,
}
_REQUIRED = ("record_id", "kind", "recorded_at")


class LedgerSqlError(Exception):
    """The ledger cannot be read as records, or the query failed."""


def query_ledger(
    ledger_root: Path, sql: str, *, as_of: datetime, controls: Iterable[str], graph: Path
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """The column names and rows of `sql` over `ledger`, `controls` and `graph`, with `$as_of` bound to `as_of`."""
    if not ledger_root.is_dir():
        raise LedgerSqlError(f"{ledger_root}: not a ledger directory")
    with duckdb.connect(":memory:") as connection:
        try:
            connection.execute("SET TimeZone = 'UTC'")
            _create_view(connection, ledger_root)
        except (duckdb.Error, OSError, ValueError, OverflowError) as exc:
            raise LedgerSqlError(f"{ledger_root}: unusable ledger: {exc}") from exc
        _create_controls(connection, controls)
        try:
            _register_graph(connection, graph)
            result = connection.execute(sql, {"as_of": as_of})
            return [column[0] for column in result.description], result.fetchall()
        except (duckdb.Error, ValueError, OverflowError) as exc:
            raise LedgerSqlError(f"query failed: {exc}") from exc


def _create_view(connection: duckdb.DuckDBPyConnection, ledger_root: Path) -> None:
    """Create `ledger` and read it once; raise if any file is not one record."""
    # The owner's file set (`ledger_store.load_records`).
    paths = sorted(ledger_root.rglob("*.jsonl"), key=lambda path: path.relative_to(ledger_root).as_posix())
    # `read_json` skips an empty file and reads several objects from one file, so check each file.
    for path in paths:
        if not isinstance(json.loads(path.read_bytes()), dict):
            raise ValueError(f"{path.name} is not one JSON object")
    if paths:
        # A view takes no parameters, so the paths are literals. DuckDB reads each as a glob: escape it.
        files = ", ".join(_literal(glob.escape(str(path.resolve()))) for path in paths)
        columns = ", ".join(f"{_literal(name)}: {_literal(type_)}" for name, type_ in _COLUMNS.items())
        # One record spans many lines despite the `.jsonl` name, hence `unstructured`.
        source = f"read_json([{files}], format = 'unstructured', hive_partitioning = false, columns = {{{columns}}})"
    else:
        # `read_json` rejects an empty file list.
        nulls = ", ".join(f"CAST(NULL AS {type_}) AS {name}" for name, type_ in _COLUMNS.items())
        source = f"(SELECT {nulls} WHERE false)"
    connection.execute(f"CREATE VIEW ledger AS SELECT * FROM {source}")  # noqa: S608 - every path and name in `source` is quoted by _literal

    # Type errors surface only when a column is read, so read every one before the query does.
    rows = connection.execute("SELECT * FROM ledger").fetchall()
    names = list(_COLUMNS)
    if any(row[names.index(name)] is None for row in rows for name in _REQUIRED):
        raise ValueError(f"a file lacks {', '.join(_REQUIRED[:-1])} or {_REQUIRED[-1]}")


def _create_controls(connection: duckdb.DuckDBPyConnection, controls: Iterable[str]) -> None:
    connection.execute("CREATE TABLE controls (control VARCHAR)")
    # One list parameter, because `executemany` rejects an empty list of rows.
    connection.execute("INSERT INTO controls SELECT DISTINCT unnest($ids::VARCHAR[])", {"ids": list(controls)})


def _register_graph(connection: duckdb.DuckDBPyConnection, graph: Path) -> None:
    # `read_json` reads its path as a glob: escape it. A variable, because a query need not use it.
    connection.execute("SET VARIABLE graph = $path", {"path": glob.escape(str(graph.absolute()))})


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"
