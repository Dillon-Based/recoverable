"""The Evidence Ledger on disk: one create-only file per record (AD-6)."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from ulid import ULID

from recoverable.adapters.errors import InputFileError
from recoverable.core import evidence

# Private alias: only this module may reach the ledger format.
from recoverable.core.model import ledger_format as _ledger_format

if TYPE_CHECKING:
    from recoverable.core.model.record import Record


def mint_ulid() -> str:
    """A new ULID for a `record_id` or `run_id`; the core only receives them."""
    return str(ULID())


def write_record(ledger_root: Path, record: Record) -> Path:
    """Write the record to its own new file; raise FileExistsError if it is there."""
    path = ledger_root / _ledger_format.relative_path(record)
    data = _ledger_format.canonical_bytes(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return path


def load_records(ledger_root: Path) -> list[Record]:
    """Every record below the root, ordered by relative path; [] if there is no ledger."""
    paths = sorted(
        ledger_root.rglob("*.jsonl"),
        key=lambda path: path.relative_to(ledger_root).as_posix(),
    )
    return parse_records((path, path.read_bytes()) for path in paths)


def parse_records(files: Iterable[tuple[Path, bytes]]) -> list[Record]:
    """The record in each file's bytes; InputFileError names the path of one that is not a record."""
    records = []
    for path, data in files:
        try:
            records.append(evidence.parse_record(data))
        except ValueError as error:
            raise InputFileError(path, error) from error
    return records


def write_sli_file(root: Path, day: datetime.date, data: bytes) -> Path:
    """Write `<root>/<day>.jsonl` to a new file; raise FileExistsError if it is there."""
    path = root / f"{day.isoformat()}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return path
