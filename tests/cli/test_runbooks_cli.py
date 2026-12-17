"""`recoverable runbooks`: files written, determinism and failures."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.builders import STARTING_IMPACT_TOLERANCE_S, component, dependency
from tests.support.runbooks import critical_section, dependency_blocks, graph_critical

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "tests/fixtures/discovery/graph.json"
AS_OF = "2026-12-08T00:00:00Z"
RUNBOOKS = ("make-a-payment.md", "view-balance.md")

pytestmark = pytest.mark.p1


def _run(
    *args: str, graph: Path = GRAPH, catalog: Path = ROOT / "tests/fixtures/services-180.yaml", cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from recoverable.cli.main import main; main()",
            "runbooks",
            "--graph",
            str(graph),
            "--catalog",
            str(catalog),
            *args,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def _files(out: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in out.glob("*")} if out.exists() else {}


@pytest.mark.covers("4.1:AC-1", "4.1:AC-2")
def test_writes_both_runbooks_and_repeat_is_byte_identical(tmp_path):
    out = tmp_path / "out"
    first = _run("--as-of", AS_OF, "--out", str(out))
    assert first.returncode == 0, first.stderr
    files = _files(out)
    assert set(files) == set(RUNBOOKS)
    assert files["make-a-payment.md"].count(b"\n- `") == 6
    assert files["view-balance.md"].count(b"\n- `") == 3
    assert (
        f"{STARTING_IMPACT_TOLERANCE_S:g} seconds".encode() in files["view-balance.md"]
        and b"\r" not in files["view-balance.md"]
    )
    assert _run("--as-of", AS_OF, "--out", str(out)).returncode == 0
    assert _files(out) == files


@pytest.mark.covers("4.1:AC-2")
def test_changed_as_of_changes_only_the_as_of_line(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    assert _run("--as-of", AS_OF, "--out", str(a)).returncode == 0
    assert _run("--as-of", "2026-12-09T01:02:03Z", "--out", str(b)).returncode == 0
    old, new = _files(a), _files(b)

    assert set(old) == set(new) == set(RUNBOOKS)
    for name in RUNBOOKS:
        old_text, new_text = old[name].decode(), new[name].decode()
        assert old_text.count("- As of: 2026-12-08T00:00:00Z\n") == 1
        assert old_text.replace("- As of: 2026-12-08T00:00:00Z", "- As of: 2026-12-09T01:02:03Z") == new_text


@pytest.mark.covers("4.1:AC-3")
def test_an_unusable_input_exits_1_naming_it_and_writes_nothing(tmp_path):
    # Every input and fault is covered in-process by tests/cli/test_inputs.py; this proves the command wiring.
    out = tmp_path / "out"
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid", encoding="utf-8")
    result = _run("--as-of", AS_OF, "--out", str(out), graph=bad)
    assert result.returncode == 1
    assert result.stderr.startswith(f"{bad}: not a valid graph") and "Traceback" not in result.stderr
    assert not out.exists()


@pytest.mark.covers("4.1:AC-3")
def test_unwritable_out_exits_1_naming_path(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    result = _run("--as-of", AS_OF, "--out", str(blocker / "sub"))
    assert result.returncode == 1
    assert str(blocker) in result.stderr and "Traceback" not in result.stderr


def test_repo_runbooks_directory_is_not_created():
    existed = (ROOT / "runbooks").exists()
    assert _run("--as-of", AS_OF, "--out", str(Path("/nonexistent-root/x"))).returncode == 1
    assert (ROOT / "runbooks").exists() == existed


@pytest.mark.covers("4.1:AC-3")
def test_catalog_service_missing_from_graph_exits_1_and_writes_nothing(tmp_path):
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    graph["dependencies"] = [d for d in graph["dependencies"] if d["business_service"] != "view-balance"]
    stale = tmp_path / "graph.json"
    stale.write_text(json.dumps(graph), encoding="utf-8")
    out = tmp_path / "out"
    result = _run("--as-of", AS_OF, "--out", str(out), graph=stale)
    assert result.returncode == 1
    assert "view-balance" in result.stderr and "Traceback" not in result.stderr
    assert not out.exists()


def test_missing_ledger_means_all_untested(tmp_path):
    out = tmp_path / "out"
    result = _run("--as-of", AS_OF, "--ledger", str(tmp_path / "no-ledger"), "--out", str(out))
    assert result.returncode == 0, result.stderr
    assert "overall Coverage: 0/9" in result.stdout
    assert _files(out)["make-a-payment.md"].count(b"Dependency Status: Untested") == 6


@pytest.mark.covers("4.2:verify")
def test_ledger_with_a_failed_result_is_shown(tmp_path):
    out = tmp_path / "out"
    ledger = ROOT / "tests/fixtures/ledgers/one-failed-result"
    result = _run("--as-of", "2026-12-07T12:00:00Z", "--ledger", str(ledger), "--out", str(out))
    assert result.returncode == 0, result.stderr
    assert "overall Coverage: 1/9" in result.stdout
    text = _files(out)["make-a-payment.md"].decode()
    assert "Dependency Status: Failing" in text
    assert "2026-12-06, Disruption Duration 190.0 s, record `01M95KKAG0F1XT0RE00000000B`" in text


@pytest.mark.covers("4.3:verify")
def test_written_runbooks_carry_recovery_steps(tmp_path):
    out = tmp_path / "out"
    assert _run("--as-of", AS_OF, "--out", str(out)).returncode == 0
    files = _files(out)
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))

    assert set(files) == set(RUNBOOKS)
    for name, raw in files.items():
        text = raw.decode()
        blocks = dependency_blocks(critical_section(text))
        assert set(blocks) == graph_critical(graph, name.removesuffix(".md"))
        for component_id, block in blocks.items():
            assert "  - Recovery steps:" in block, component_id
            assert re.search(r"^\s+1\. \S", block, re.MULTILINE), component_id
        assert "No recovery steps are written" not in text


@pytest.mark.covers("4.4:verify")
def test_base_graph_prints_diffs_and_writes_no_files(tmp_path):
    data = json.loads(GRAPH.read_text(encoding="utf-8"))
    data["components"].append(component("config-svc"))
    for service in ("make-a-payment", "view-balance"):
        data["dependencies"].append(dependency(service, "config-svc"))
    proposed = tmp_path / "proposed.json"
    proposed.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "out"
    args = ("--as-of", AS_OF, "--out", str(out), "--base-graph", str(GRAPH))
    first = _run(*args, graph=proposed)
    assert first.returncode == 0, first.stderr
    assert first.stdout.count("+- `config-svc`") == 2
    assert not out.exists()
    assert _run(*args, graph=proposed).stdout == first.stdout
    same = _run(*args)
    assert same.returncode == 0 and same.stdout == "" and not out.exists()
