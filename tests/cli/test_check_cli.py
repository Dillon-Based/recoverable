"""`recoverable check`: the comment, determinism, no writes and failures."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.builders import component, dependency
from tests.support.base_dir import base_dir

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "tests/fixtures/discovery/graph.json"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
AS_OF = "2026-12-07T12:00:00Z"
MARKER = "<!-- recoverable:resilience-check -->"

pytestmark = pytest.mark.p1


def _run(
    *,
    base: Path = GRAPH,
    head: Path = GRAPH,
    ledger: Path = LEDGER,
    catalog: Path = CATALOG,
    sli: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as directory:
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "from recoverable.cli.main import main; main()",
                "check",
                "--base-graph",
                str(base),
                "--head-graph",
                str(head),
                "--catalog",
                str(catalog),
                "--as-of",
                AS_OF,
                "--base",
                str(base_dir(Path(directory), ledger=ledger, sli=sli)),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )


def _head(tmp_path: Path) -> Path:
    data = json.loads(GRAPH.read_text(encoding="utf-8"))
    data["components"].append(component("config-svc"))
    for service in ("make-a-payment", "view-balance"):
        data["dependencies"].append(dependency(service, "config-svc"))
    path = tmp_path / "head.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _status() -> str:
    return subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout


@pytest.mark.covers("6.1:AC-1")
def test_added_dependency_is_named_in_each_section(tmp_path):
    result = _run(head=_head(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"{MARKER}\n")
    assert (
        result.stdout.splitlines().count("- `config-svc`") == 2
        and "- `config-svc`: `make-a-payment`, `view-balance`" in result.stdout
    )
    assert result.stdout.count("```diff") == 2
    assert "## Policy Findings" in result.stdout  # which findings: tests/policies/


def test_rerunning_check_gives_the_same_comment(tmp_path):
    head = _head(tmp_path)
    first = _run(head=head)
    assert first.returncode == 0, first.stderr
    assert _run(head=head).stdout == first.stdout


@pytest.mark.covers("6.1:AC-3")
def test_check_writes_nothing_to_the_checkout(tmp_path):
    head = _head(tmp_path)
    before = _status()
    result = _run(head=head)
    assert result.returncode == 0, result.stderr
    assert _status() == before


@pytest.mark.covers("6.1:AC-2")
def test_identical_graphs_say_there_is_no_change():
    result = _run()
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(MARKER) and "No change" in result.stdout and "##" not in result.stdout


def test_missing_ledger_means_everything_is_untested(tmp_path):
    result = _run(ledger=tmp_path / "none")
    assert result.returncode == 0 and "## Untested Dependencies" in result.stdout


@pytest.mark.parametrize("which", ["missing-base", "service-absent"])
def test_bad_input_names_the_path_exits_1_and_prints_nothing(tmp_path, which):
    # Every input and fault is covered in-process by tests/cli/test_inputs.py; this proves the command wiring
    # and the catalog-against-graph rule, which stays in the command.
    thin = tmp_path / "thin.json"
    data = json.loads(GRAPH.read_text(encoding="utf-8"))
    data["dependencies"] = [d for d in data["dependencies"] if d["business_service"] != "view-balance"]
    thin.write_text(json.dumps(data), encoding="utf-8")
    kwargs, culprit = {
        "missing-base": ({"base": tmp_path / "nope.json"}, tmp_path / "nope.json"),
        "service-absent": ({"head": thin}, thin),
    }[which]
    result = _run(**kwargs)
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith(f"{culprit}: ") and "Traceback" not in result.stderr


@pytest.mark.covers("11.1:verify")
def test_bad_policies_folder_or_missing_conftest_exits_1_printing_nothing(tmp_path):
    broken = base_dir(tmp_path, name="broken", policies=None)
    missing = broken / "policies"
    args = [
        sys.executable,
        "-c",
        "from recoverable.cli.main import main; main()",
        "check",
        "--base-graph",
        str(GRAPH),
        "--head-graph",
        str(GRAPH),
        "--catalog",
        str(CATALOG),
        "--as-of",
        AS_OF,
    ]
    result = subprocess.run([*args, "--base", str(broken)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 1 and result.stdout == "" and str(missing) in result.stderr
    import os

    env = {**os.environ, "PATH": ""}
    whole = str(base_dir(tmp_path))
    result = subprocess.run([*args, "--base", whole], cwd=ROOT, capture_output=True, text=True, env=env)
    assert result.returncode == 1 and result.stdout == "" and "conftest" in result.stderr


def _exhausting_sli(tmp_path: Path) -> Path:
    """20 check-latency points in the window, 2 of them bad: attainment 90% against a 95% target."""
    root = tmp_path / "sli"
    root.mkdir()
    lines = [
        json.dumps(
            {
                "schema_version": 1,
                "sli": "check-latency",
                "day": "2026-12-06",
                "run_id": n + 1,
                "value": 200.0 if n < 2 else 60.0,
                "good": n >= 2,
                "as_of": "2026-12-06T12:00:00Z",
                "seeded": False,
            }
        )
        for n in range(20)
    ]
    (root / "2026-12-06.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


@pytest.mark.covers("13.1:AC-2", "13.1:verify")
def test_exhausted_check_latency_adds_the_error_budget_section_and_exits_0(tmp_path):
    before = _status()
    result = _run(sli=_exhausting_sli(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"{MARKER}\nNo change")
    assert (
        "## Error budget\n\n- `check-latency`: attainment 90.0% against a target of 95.0%; budget exhausted\n"
        in result.stdout
    )
    assert "https://github.com/Dillon-Based/recoverable/blob/main/docs/error-budget-policy.md" in result.stdout
    assert _status() == before


@pytest.mark.covers("13.1:verify")
def test_missing_sli_directory_has_no_error_budget_section(tmp_path):
    result = _run(sli=tmp_path / "none")
    assert result.returncode == 0, result.stderr
    assert "Error budget" not in result.stdout and "##" not in result.stdout


@pytest.mark.covers("15.1:verify")
def test_forecast_in_base_ledger_preserves_the_check_comment(tmp_path):
    head = _head(tmp_path)
    before = _run(head=head)
    assert before.returncode == 0 and "config-svc" in before.stdout, before.stderr
    ledger = shutil.copytree(LEDGER, tmp_path / "ledger")
    shutil.copytree(LEDGER.parent / "one-forecast", ledger, dirs_exist_ok=True)
    after = _run(head=head, ledger=ledger)
    assert after.returncode == 0, after.stderr
    assert after.stdout == before.stdout
