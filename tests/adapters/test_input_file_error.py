"""Each loader of a directory names the exact file at fault, apart from its reason, so a caller can print the path once."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.errors import InputFileError
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_sli_points, load_slos

pytestmark = pytest.mark.p1


@pytest.mark.parametrize(
    ("loader", "bad_file", "content"),
    [
        (load_records, "2026/bad.jsonl", "{not json\n"),
        (load_sli_points, "2026-12-01.jsonl", "{not json\n"),
        (load_control_map, "bad.yaml", "links: ["),
        (load_slos, "slos.yaml", "schema_version: true\nslos: []\n"),
    ],
)
def test_the_error_names_the_exact_file_and_keeps_the_reason_apart(
    tmp_path: Path, loader: Callable[[Path], object], bad_file: str, content: str
) -> None:
    path = tmp_path / bad_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    given = path if loader is load_slos else tmp_path

    with pytest.raises(InputFileError) as raised:
        loader(given)

    assert raised.value.path == path
    assert raised.value.reason and str(path) not in raised.value.reason
    assert str(raised.value) == f"{path}: {raised.value.reason}"


def test_a_missing_control_map_names_the_directory(tmp_path: Path) -> None:
    with pytest.raises(InputFileError) as raised:
        load_control_map(tmp_path / "absent")

    assert (raised.value.path, raised.value.reason) == (tmp_path / "absent", "Control Map directory does not exist")
