"""The Evidence Ledger on disk: one create-only file per record (AD-6)."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError
from ulid import ULID

from recoverable.adapters.errors import InputFileError
from recoverable.core import evidence

# Private alias: only this module may reach the ledger format.
from recoverable.core.model import ledger_format as _ledger_format
from recoverable.core.model.types import UtcDatetime

if TYPE_CHECKING:
    from recoverable.core.model.record import ExperimentRecord, Record

WHAT_IF_COMPONENT = "redis"
WHAT_IF_RECORD = "redis-fallback.jsonl"
WHAT_IF_AS_OF = "as_of"


@dataclass(frozen=True)
class HypotheticalEvidence:
    """A hand-written Experiment Record that no Experiment produced, and the time it is laid over the ledger at.

    It is never part of the Evidence Ledger: `load_records` cannot return it.
    """

    record: ExperimentRecord
    record_path: Path
    as_of: datetime.datetime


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


def load_what_if(directory: Path) -> HypotheticalEvidence:
    """The hypothetical `redis` record and pinned `as_of` of `directory`; InputFileError names the unusable file.

    The record file holds exactly one Experiment Record, targeting `redis`, not aborted, with every Result passed, no Control
    stamped, and started and recorded at or before `as_of`.
    """
    as_of_path, record_path = directory / WHAT_IF_AS_OF, directory / WHAT_IF_RECORD
    try:
        as_of = TypeAdapter(UtcDatetime).validate_python(as_of_path.read_text(encoding="utf-8").strip())
    except ValidationError:
        raise InputFileError(as_of_path, "not a UTC RFC 3339 timestamp with Z") from None
    except (OSError, ValueError) as error:
        raise InputFileError(as_of_path, error) from error
    try:
        (record,) = parse_records([(record_path, record_path.read_bytes())])  # one file is one record
    except OSError as error:
        raise InputFileError(record_path, error) from error
    if record.kind != "experiment" or record.body.target_component != WHAT_IF_COMPONENT:
        raise InputFileError(record_path, f"not an Experiment Record targeting {WHAT_IF_COMPONENT}")
    if record.body.aborted:
        raise InputFileError(record_path, "a hypothetical record is never aborted")
    results = record.body.results
    if not results or any(r.component != WHAT_IF_COMPONENT or not r.passed for r in results):
        raise InputFileError(record_path, f"every Result must be a passed {WHAT_IF_COMPONENT} Result")
    if record.controls:
        raise InputFileError(record_path, "a hypothetical record stamps no Control")
    if max(record.recorded_at, record.body.started_at) > as_of:
        raise InputFileError(record_path, f"started_at and recorded_at must be at or before {as_of_path}")
    return HypotheticalEvidence(record, record_path, as_of)


def write_sli_file(root: Path, day: datetime.date, data: bytes) -> Path:
    """Write `<root>/<day>.jsonl` to a new file; raise FileExistsError if it is there."""
    path = root / f"{day.isoformat()}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return path
