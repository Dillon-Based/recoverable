"""`recoverable report`: files written, Coverage recomputed from the ledger, determinism and failures."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "tests/fixtures/discovery/graph.json"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
AS_OF = "2026-12-07T12:00:00Z"

pytestmark = pytest.mark.p1


def _run(*args: str, graph: Path = GRAPH, catalog: Path = CATALOG, ledger: Path = LEDGER) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "report",
         "--graph", str(graph), "--catalog", str(catalog), "--ledger", str(ledger), "--as-of", AS_OF, *args],
        cwd=ROOT, capture_output=True, text=True,
    )


def _overall(html: str) -> str:
    return re.search(r'data-coverage="overall">([^<]+)<', html)[1]


def _rows(html: str) -> dict[tuple[str, str], str]:
    pattern = r'<tr data-service="([^"]+)" data-component="([^"]+)"><td>[^<]*</td><td data-status="([^"]+)"'
    return {(s, c): status for s, c, status in re.findall(pattern, html)}


def test_fixture_run_writes_both_files(tmp_path):
    result = _run("--out", str(tmp_path))
    assert result.returncode == 0, result.stderr
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    data = json.loads((tmp_path / "data/site-data.json").read_text(encoding="utf-8"))
    assert _overall(html) == "8/9" == data["coverage"]["text"]
    rows = _rows(html)
    assert len(rows) == 9
    assert rows[("make-a-payment", "card-network")] == "Failing"
    assert sorted(v for v in rows.values()) == ["Failing"] + ["Passing"] * 8
    assert str(tmp_path / "index.html") in result.stdout


def test_coverage_recomputed_from_ledger_files_matches_page(tmp_path):
    assert _run("--out", str(tmp_path)).returncode == 0
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    latest: dict[tuple[str, str], tuple[str, str, bool]] = {}
    for path in LEDGER.rglob("*.jsonl"):
        record = json.loads(path.read_text(encoding="utf-8"))
        for r in record["body"]["results"]:
            key = (r["business_service"], r["component"])
            stamp = (record["recorded_at"], record["record_id"], r["passed"])
            if key not in latest or stamp[:2] > latest[key][:2]:
                latest[key] = stamp
    rows = _rows(html)
    for key, (_, _, passed) in latest.items():
        assert rows[key] == ("Passing" if passed else "Failing")
    assert _overall(html) == f"{sum(v[2] for v in latest.values())}/{len(latest)}"
    for service in {s for s, _ in latest}:
        mine = [v for k, v in latest.items() if k[0] == service]
        assert re.search(rf'data-coverage="{service}">{sum(v[2] for v in mine)}/{len(mine)}<', html)


def test_missing_ledger_is_all_untested(tmp_path):
    result = _run("--out", str(tmp_path / "out"), ledger=tmp_path / "nope")
    assert result.returncode == 0, result.stderr
    html = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert _overall(html) == "0/9" and set(_rows(html).values()) == {"Untested"}


def test_repeat_is_byte_identical_and_page_is_self_contained(tmp_path):
    assert _run("--out", str(tmp_path)).returncode == 0
    first = {p.name: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert _run("--out", str(tmp_path)).returncode == 0
    assert first == {p.name: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert b"http" not in first["index.html"]


def test_site_is_gitignored():
    assert subprocess.run(["git", "check-ignore", "site/"], cwd=ROOT).returncode == 0


@pytest.mark.parametrize("which", ["missing-graph", "bad-graph", "missing-catalog", "bad-catalog", "bad-ledger"])
def test_bad_input_exits_1_and_writes_nothing(tmp_path, which):
    out = tmp_path / "out"
    bad = tmp_path / "bad"
    bad.write_text("{not valid", encoding="utf-8")
    ledger = tmp_path / "ledger"
    (ledger / "2026").mkdir(parents=True)
    (ledger / "2026/x-experiment-01M95KKAG0F1XT0RE00000000F.jsonl").write_text("{not valid", encoding="utf-8")
    kwargs = {
        "missing-graph": {"graph": tmp_path / "nope.json"},
        "bad-graph": {"graph": bad},
        "missing-catalog": {"catalog": tmp_path / "nope.yaml"},
        "bad-catalog": {"catalog": bad},
        "bad-ledger": {"ledger": ledger},
    }[which]
    result = _run("--out", str(out), **kwargs)
    assert result.returncode == 1
    assert "Traceback" not in result.stderr and result.stderr.strip()
    assert not out.exists()


def test_catalog_service_absent_from_graph_names_it(tmp_path):
    catalog = tmp_path / "services.yaml"
    text = CATALOG.read_text(encoding="utf-8")
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    graph["dependencies"] = [d for d in graph["dependencies"] if d["business_service"] != "view-balance"]
    short = tmp_path / "graph.json"
    short.write_text(json.dumps(graph), encoding="utf-8")
    catalog.write_text(text, encoding="utf-8")
    result = _run("--out", str(tmp_path / "out"), graph=short, catalog=catalog)
    assert result.returncode == 1 and "view-balance" in result.stderr
    assert not (tmp_path / "out").exists()


def test_schemas_check_passes():
    result = subprocess.run([sys.executable, "-c", "from recoverable.cli.main import main; main()", "schemas", "--check"],
                            cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
