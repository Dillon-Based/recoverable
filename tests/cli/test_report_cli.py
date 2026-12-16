"""`recoverable report`: files written, Coverage recomputed from the ledger, determinism and failures."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import mint_ulid, write_record
from tests.core.test_export import FORECAST, _experiment

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "tests/fixtures/discovery/graph.json"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
AS_OF = "2026-12-07T12:00:00Z"

pytestmark = pytest.mark.p1


def _run(
    *args: str, graph: Path = GRAPH, catalog: Path = CATALOG, ledger: Path = LEDGER
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from recoverable.cli.main import main; main()",
            "report",
            "--graph",
            str(graph),
            "--catalog",
            str(catalog),
            "--ledger",
            str(ledger),
            "--as-of",
            AS_OF,
            *args,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def _overall(html: str) -> str:
    return re.search(r'data-coverage="overall">([^<]+)<', html)[1]


def _rows(html: str) -> dict[tuple[str, str], str]:
    pattern = r'<tr data-service="([^"]+)" data-component="([^"]+)"><td>[^<]*</td><td data-status="([^"]+)"'
    return {(s, c): status for s, c, status in re.findall(pattern, html)}


@pytest.mark.covers("7.1:AC-1")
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


@pytest.mark.covers("7.1:AC-2")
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


@pytest.mark.covers("7.1:AC-3")
def test_missing_ledger_is_all_untested(tmp_path):
    result = _run("--out", str(tmp_path / "out"), ledger=tmp_path / "nope")
    assert result.returncode == 0, result.stderr
    html = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert _overall(html) == "0/9" and set(_rows(html).values()) == {"Untested"}


@pytest.mark.covers("7.1:AC-4", "7.1:AC-6")
def test_repeat_is_byte_identical_and_page_is_self_contained(tmp_path):
    assert _run("--out", str(tmp_path)).returncode == 0
    first = {p.name: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert _run("--out", str(tmp_path)).returncode == 0
    assert first == {p.name: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert b"http" not in first["index.html"]


@pytest.mark.covers("7.1:AC-6")
def test_site_is_gitignored():
    assert subprocess.run(["git", "check-ignore", "site/"], cwd=ROOT).returncode == 0


def test_an_unusable_input_exits_1_naming_it_and_writes_nothing(tmp_path):
    # Every input and fault is covered in-process by tests/cli/test_inputs.py; this proves the command wiring.
    out = tmp_path / "out"
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid", encoding="utf-8")
    result = _run("--out", str(out), graph=bad)
    assert result.returncode == 1
    assert result.stderr.startswith(f"{bad}: not a valid graph") and "Traceback" not in result.stderr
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


@pytest.mark.covers("7.1:AC-5", "8.2:verify", "8.3:verify")
def test_schemas_check_passes():
    result = subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "schemas", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _page(tmp_path, **kwargs) -> tuple[str, dict]:
    result = _run("--out", str(tmp_path), **kwargs)
    assert result.returncode == 0, result.stderr
    return (
        (tmp_path / "index.html").read_text(encoding="utf-8"),
        json.loads((tmp_path / "data/site-data.json").read_text(encoding="utf-8")),
    )


def _field(html: str, attribute: str, service: str, field: str) -> str:
    block = re.search(rf'<p data-{attribute}="{service}"[^>]*>(.*?)</p>', html)[1]
    return re.search(rf'data-field="{field}">([^<]+)<', block)[1]


@pytest.mark.covers("7.2:verify")
def test_page_shows_tolerance_and_duration_of_both_services(tmp_path):
    html, data = _page(tmp_path)
    for service in ("make-a-payment", "view-balance"):
        assert _field(html, "tolerance", service, "tolerance") == "180 s"
    # The latest Result of make-a-payment is card-network's 190 s; of view-balance, postgres's 12 s.
    assert _field(html, "disruption", "make-a-payment", "duration") == "190 s"
    assert _field(html, "disruption", "view-balance", "duration") == "12 s"
    assert 'data-disruption="make-a-payment" data-lower-bound="false"' in html
    assert [s["disruption"]["seconds"] for s in data["business_services"]] == [190.0, 12.0]


@pytest.mark.covers("7.2:verify")
def test_aborted_result_is_shown_as_a_lower_bound(tmp_path):
    ledger = tmp_path / "ledger"
    shutil.copytree(LEDGER, ledger)
    path = next(ledger.rglob("*0000000M.jsonl"))
    record = json.loads(path.read_text(encoding="utf-8"))
    result = record["body"]["results"][0]
    result["aborted"], result["passed"] = True, False
    path.write_text(json.dumps(record), encoding="utf-8")
    html, _ = _page(tmp_path / "out", ledger=ledger)
    assert _field(html, "disruption", "make-a-payment", "duration") == "at least 190 s"
    assert 'data-disruption="make-a-payment" data-lower-bound="true"' in html
    assert _field(html, "disruption", "view-balance", "duration") == "12 s"


@pytest.mark.covers("7.2:verify")
def test_concentration_risks_and_third_party_components_are_apart(tmp_path):
    html, data = _page(tmp_path)
    concentration = html.split('data-section="concentration-risks"')[1].split("</section>")[0]
    third_party = html.split('data-section="third-party-components"')[1].split("</section>")[0]
    assert re.findall(r'data-concentration="([^"]+)"', concentration) == ["api", "ledger-svc", "postgres"]
    assert "card-network" not in concentration
    assert re.findall(r'data-third-party="([^"]+)"', third_party) == ["card-network"]
    assert [r["component"] for r in data["concentration_risks"]] == ["api", "ledger-svc", "postgres"]


@pytest.mark.covers("7.2:verify")
def test_empty_ledger_renders_every_dependency_untested_with_no_duration(tmp_path):
    html, _ = _page(tmp_path, ledger=tmp_path / "nope")
    assert set(_rows(html).values()) == {"Untested"}
    assert _field(html, "disruption", "make-a-payment", "duration") == "none"
    assert _field(html, "tolerance", "view-balance", "tolerance") == "180 s"
    assert 'data-concentration="postgres"' in html and 'data-third-party="card-network"' in html


@pytest.mark.covers("7.1:AC-6", "7.2:verify")
def test_page_references_no_other_origin(tmp_path):
    html, _ = _page(tmp_path)
    assert not re.search(r"https?:|//[\w.-]+\.\w|@import|<script|<link|<img|<iframe|url\(", html, re.IGNORECASE)
    assert "http" not in html.lower()


def test_report_writes_slos_from_the_committed_files(tmp_path):
    result = _run("--out", str(tmp_path))
    assert result.returncode == 0, result.stderr
    data = json.loads((tmp_path / "data/site-data.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in data["slos"]] == ["check-latency", "check-success", "evidence-freshness"]


@pytest.mark.covers("15.5:AC-1")
def test_a_forecast_and_the_later_experiment_reach_site_data(tmp_path):
    ledger = tmp_path / "ledger"
    after = FORECAST.body.as_of + timedelta(days=1)
    experiment = _experiment(
        mint_ulid(), target="postgres", recorded_at=after, results=(("make-a-payment", 42.0, False),)
    )
    for record in (FORECAST, experiment):
        write_record(ledger, record)

    result = _run(
        "--as-of", (after + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "--out", str(tmp_path), ledger=ledger
    )

    assert result.returncode == 0, result.stderr
    [entry] = json.loads((tmp_path / "data/site-data.json").read_text(encoding="utf-8"))["forecasts"]
    assert entry["record_id"] == FORECAST.record_id
    predicted = [p.model_dump(mode="json") for p in FORECAST.body.forecast.durations]
    assert [{k: v for k, v in pair.items() if k != "measured"} for pair in entry["pairs"]] == predicted
    measured = {(p["business_service"], p["component"]): [m["seconds"] for m in p["measured"]] for p in entry["pairs"]}
    assert measured[("make-a-payment", "postgres")] == [42.0]
