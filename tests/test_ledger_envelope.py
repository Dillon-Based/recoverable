"""Every ledger file passes the published schema and the model (P0-002, AD-6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from recoverable.core.evidence import parse_record
from recoverable.core.model import ledger_format

pytestmark = pytest.mark.p0


def _ledger_files(ledger_root: Path) -> list[Path]:
    """Every file or symlink below the root, less hidden ones the ledger store would not load."""
    return sorted(
        path
        for path in ledger_root.rglob("*")
        if (path.is_symlink() or not path.is_dir())
        and (
            path.name.endswith(".jsonl")
            or not any(part.startswith(".") for part in path.relative_to(ledger_root).parts)
        )
    )


def envelope_errors(ledger_root: Path, schema: dict) -> list[str]:
    """`path: problem` for every file that is not a valid ledger record."""
    validator = Draft202012Validator(schema)
    errors = []
    for path in _ledger_files(ledger_root):
        if path.is_symlink() or path.suffix != ".jsonl":
            errors.append(f"{path}: only regular .jsonl files belong in the ledger")
            continue
        try:
            data = path.read_bytes()
            document = json.loads(data)
        except (OSError, ValueError) as error:
            errors.append(f"{path}: {error}")
            continue
        if found := sorted(f"{e.json_path}: {e.message}" for e in validator.iter_errors(document)):
            errors.extend(f"{path}: schema: {problem}" for problem in found)
            continue
        # The schema cannot express every rule, so the model has the last word.
        try:
            record = parse_record(data)
        except ValueError as error:
            errors.append(f"{path}: model: {error}")
            continue
        # Also stops a copy of a record counting as a second one.
        expected = ledger_format.relative_path(record).as_posix()
        if path.relative_to(ledger_root).as_posix() != expected:
            errors.append(f"{path}: name: this record belongs at {expected}")
    return errors


@pytest.fixture
def schema(repo_root: Path) -> dict:
    document = json.loads((repo_root / "schemas/record.schema.json").read_bytes())
    Draft202012Validator.check_schema(document)
    return document


@pytest.mark.covers("2.4:AC-2")
def test_this_repositorys_ledger_is_valid(repo_root: Path, schema: dict) -> None:
    assert envelope_errors(repo_root / "evidence/ledger", schema) == []


def test_fixture_records_of_both_kinds_are_valid(repo_root: Path, schema: dict) -> None:
    """The repository has no ledger yet, so this shows the check is not vacuous."""
    fixtures = repo_root / "tests/fixtures"
    roots = [fixtures / "experiment", *sorted(p for p in (fixtures / "ledgers").iterdir() if p.is_dir())]
    kinds = {json.loads(path.read_bytes())["kind"] for root in roots for path in _ledger_files(root)}

    assert kinds == {"discovery", "experiment"}
    assert [error for root in roots for error in envelope_errors(root, schema)] == []


@pytest.fixture
def record(repo_root: Path) -> dict:
    [path] = (repo_root / "tests/fixtures/experiment").rglob("*.jsonl")
    return json.loads(path.read_bytes())


def _errors_for(tmp_path: Path, schema: dict, name: str, text: str) -> tuple[Path, list[str]]:
    path = tmp_path / "2026" / name
    path.parent.mkdir()
    path.write_text(text, encoding="utf-8")
    return path, envelope_errors(tmp_path, schema)


@pytest.mark.parametrize(
    ("change", "layer"),
    [
        (lambda r: r.update(schema_version="1"), "schema"),
        (lambda r: r.update(surprise=True), "schema"),
        (lambda r: r.pop("run_id"), "schema"),
        (lambda r: r["body"]["results"][0].update(extra=1), "schema"),
        (lambda r: r.update(recorded_at="2026-12-07T12:00:00+00:00"), "model"),
        (lambda r: r.update(controls=["b", "a"]), "model"),
        (lambda r: r["body"]["results"][0].update(aborted=True, passed=True), "model"),
    ],
    ids=[
        "wrong-type",
        "extra-field",
        "missing-field",
        "nested-extra",
        "offset-timestamp",
        "unsorted-controls",
        "aborted-passed",
    ],
)
def test_a_bad_record_is_reported_by_path(tmp_path, schema, record, change, layer):
    change(record)

    path, errors = _errors_for(tmp_path, schema, "bad.jsonl", json.dumps(record))

    assert errors
    assert all(error.startswith(f"{path}: {layer}: ") for error in errors)


@pytest.mark.parametrize(
    ("name", "text"),
    [("bad.jsonl", "{not json"), ("empty.jsonl", ""), ("notes.md", "# notes"), ("record.json", "{}")],
)
def test_a_file_that_is_no_record_is_reported_by_path(tmp_path, schema, name, text):
    path, errors = _errors_for(tmp_path, schema, name, text)

    assert len(errors) == 1
    assert errors[0].startswith(f"{path}: ")


def test_a_symlink_is_reported_even_when_broken(tmp_path, schema):
    link = tmp_path / "gone.jsonl"
    link.symlink_to("nowhere")

    assert envelope_errors(tmp_path, schema) == [f"{link}: only regular .jsonl files belong in the ledger"]


@pytest.mark.parametrize("name", [".hidden.jsonl", ".dir/record.jsonl", ".jsonl"])
def test_a_hidden_jsonl_file_is_still_validated(tmp_path, schema, name):
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("{not json", encoding="utf-8")

    [error] = envelope_errors(tmp_path, schema)

    assert error.startswith(f"{path}: ")


@pytest.mark.parametrize("copy", ["2026/copy.jsonl", "2025/{name}"])
def test_a_valid_record_away_from_its_own_path_is_reported(tmp_path, schema, repo_root, copy):
    [source] = (repo_root / "tests/fixtures/experiment").rglob("*.jsonl")
    path = tmp_path / copy.format(name=source.name)
    path.parent.mkdir()
    path.write_bytes(source.read_bytes())

    assert envelope_errors(tmp_path, schema) == [f"{path}: name: this record belongs at 2026/{source.name}"]


def test_other_hidden_files_are_ignored(tmp_path, schema):
    (tmp_path / ".gitkeep").touch()

    assert envelope_errors(tmp_path, schema) == []
