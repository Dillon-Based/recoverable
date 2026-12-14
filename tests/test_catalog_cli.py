"""CLI errors are actionable and never expose a traceback for input errors."""

import subprocess
import sys
from pathlib import Path

import pytest


def run(*args):
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "validate", *map(str, args)],
        capture_output=True,
        text=True,
    )


@pytest.mark.covers("1.4:AC-1")
def test_default_catalog():
    result = run()
    assert result.returncode == 0, result.stderr


@pytest.mark.covers("1.4:AC-2")
def test_duplicate_service_id(tmp_path):
    path = tmp_path / "services.yaml"
    path.write_text("services:\n  make-a-payment: {}\n  make-a-payment: {}\n")
    result = run(path)
    assert result.returncode != 0
    assert str(path) in result.stderr and "make-a-payment" in result.stderr and "duplicate" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.covers("1.4:AC-2")
def test_semantic_error_names_file_id_and_field(tmp_path):
    text = Path("services.yaml").read_text().replace("entry_point: api", "entry_point: unknown", 1)
    path = tmp_path / "invalid.yaml"
    path.write_text(text)
    result = run(path)
    assert result.returncode != 0
    assert all(part in result.stderr for part in (str(path), "make-a-payment", "entry_point"))


def test_missing_and_malformed_files(tmp_path):
    for path in (tmp_path / "missing.yaml", tmp_path / "malformed.yaml"):
        if path.name.startswith("malformed"):
            path.write_text("services: [\n")
        result = run(path)
        assert result.returncode != 0
        assert str(path) in result.stderr and "Traceback" not in result.stderr


def test_invalid_yaml_timestamp_reports_error(tmp_path):
    path = tmp_path / "invalid-timestamp.yaml"
    path.write_text("date: 2026-99-99\n")
    result = run(path)
    assert result.returncode != 0
    assert str(path) in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.p1
@pytest.mark.parametrize(
    "content", [None, "services: [\n", "components: []\nservices: {}\n"], ids=["missing", "malformed", "invalid"]
)
def test_probe_names_an_unreadable_catalog(tmp_path, content):
    path = tmp_path / "services.yaml"
    if content is not None:
        path.write_text(content)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from recoverable.cli.main import main; main()",
            "probe",
            "http://127.0.0.1:1",
            "--catalog",
            "--catalog-path",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert str(path) in result.stderr and "Traceback" not in result.stderr
