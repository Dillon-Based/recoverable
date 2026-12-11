"""The committed schemas match the models, and drift is reported by file (P2-006)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from recoverable.adapters.schema_files import schema_drift, write_schemas
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.schemas import schema_files

pytestmark = pytest.mark.p0


@pytest.mark.covers("2.4:AC-2", "2.7:AC-1", "3.1:AC-3", "3.2:AC-2", "3.3:AC-4", "3.4:AC-3", "3.5:AC-3")
def test_committed_schemas_match_the_models(repo_root: Path) -> None:
    assert schema_drift(repo_root / "schemas", schema_files()) == []


def test_schema_bytes_are_canonical_json() -> None:
    data = schema_files()["record.schema.json"]

    assert data == canonical_json_bytes(json.loads(data))
    assert canonical_json_bytes({"b": 1, "a": [2]}) == b'{\n  "a": [\n    2\n  ],\n  "b": 1\n}\n'


@pytest.mark.covers("2.4:AC-3")
def test_every_missing_or_differing_file_in_the_set_is_named(tmp_path: Path) -> None:
    schemas = {"one.schema.json": b"1\n", "two.schema.json": b"2\n", "ok.schema.json": b"3\n"}
    write_schemas(tmp_path, schemas)
    (tmp_path / "one.schema.json").write_bytes(b"stale\n")
    (tmp_path / "two.schema.json").unlink()

    assert schema_drift(tmp_path, schemas) == [
        f"{tmp_path / 'one.schema.json'}: differs from the models",
        f"{tmp_path / 'two.schema.json'}: missing",
    ]


def test_writing_repairs_drift(tmp_path: Path) -> None:
    directory = tmp_path / "schemas"
    schemas = {"one.schema.json": b"1\n"}

    write_schemas(directory, schemas)
    (directory / "one.schema.json").write_bytes(b"stale\n")
    write_schemas(directory, schemas)

    assert schema_drift(directory, schemas) == []
