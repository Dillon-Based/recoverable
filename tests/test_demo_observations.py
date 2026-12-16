"""Criterion verdicts over real report and Runbook artifacts, with RDS stubbed."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import write_record
from recoverable.cli.report import report
from recoverable.cli.runbooks import runbooks
from recoverable.core.evidence import build_discovery_record, parse_record
from scripts import demo_observations as demo

pytestmark = pytest.mark.p1


@pytest.fixture
def session(repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)
    progress = tmp_path / "progress"
    progress.mkdir()
    (progress / "discovered").touch()
    expected = (repo_root / "tests/fixtures/discovery/graph.json").read_text()
    live = json.loads(expected)
    live["basis"] = "state"
    graph = Path("state/graph.json")
    graph.parent.mkdir()
    graph.write_text(json.dumps(live))
    ledger = Path("evidence/ledger")
    shutil.copytree(repo_root / "tests/fixtures/ledgers/full-coverage-one-failed", ledger)
    # The generic report fixture fails card-network. The demo's calibrated fault is Redis.
    for path in ledger.rglob("*.jsonl"):
        record = json.loads(path.read_text())
        if record["body"]["target_component"] in ("card-network", "redis"):
            for result in record["body"]["results"]:
                result["passed"] = result["component"] == "card-network"
                result["disruption_duration_s"] = 0.0 if result["passed"] else result["impact_tolerance_s"] + 1.0
            path.write_text(json.dumps(record))
    as_of = datetime.fromisoformat("2026-12-08T00:00:00Z")
    write_record(
        ledger,
        build_discovery_record(
            graph.read_bytes(),
            record_id="01M95KKAG0F1XT0RE00000000N",
            run_id="01M95KKAG0F1XT0RE00000000P",
            as_of=as_of,
            control_map=load_control_map(repo_root / "controls"),
        ),
    )
    shutil.copyfile(repo_root / "experiments.yaml", "experiments.yaml")
    catalog = repo_root / "services.yaml"
    runbooks(graph, catalog, as_of, Path("runbooks"), repo_root / "templates/runbook", ledger)
    report(
        graph,
        catalog,
        as_of,
        Path("site/report"),
        repo_root / "templates/report",
        ledger,
        repo_root / "controls",
        repo_root / "slo/slos.yaml",
        repo_root / "slo/sli",
        Path("what-if/redis-fallback-forecast.json"),
    )
    return sorted(ledger.rglob("*.jsonl")), expected, progress


def _rds_event(files: list[Path]) -> dict:
    postgres = next(
        record
        for path in files
        if (record := parse_record(path.read_bytes())).kind == "experiment"
        and record.body.target_component == "postgres"
    )
    return {
        "Date": postgres.body.ended_at.isoformat(),
        "EventCategories": ["failover"],
        "Message": "Multi-AZ instance failover completed",
        "SourceIdentifier": "recoverable-postgres",
        "SourceType": "db-instance",
    }


def test_demo_matches_graph_and_counts_current_records(session, monkeypatch) -> None:
    files, expected, progress = session
    event = _rds_event(files)

    def describe_events(argv, **kwargs):
        assert argv[:3] == ["aws", "rds", "describe-events"]
        assert argv[argv.index("--end-time") + 1] == event["Date"]
        return CompletedProcess(argv, 0, stdout=json.dumps({"Events": [event]}))

    monkeypatch.setattr(demo.subprocess, "run", describe_events)

    verdicts = demo.demo_observations(files, expected, progress, exit_code=0)

    assert {requirement: status for requirement, (status, _) in verdicts.items()} == {
        "3.4:AC-1": "pass",
        "3.4:AC-2": "pass",
        "5.6:verify": "pass",
        "7.6:verify": "pass",
    }, verdicts
    assert "8/9 Coverage" in verdicts["7.6:verify"][1]
    assert "RDS Multi-AZ failover completed at" in verdicts["5.6:verify"][1]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("Date", "2026-12-06T10:00:00+00:00"),
        ("Message", "The Multi-AZ failover has started."),
        ("SourceIdentifier", "other-db"),
    ],
)
def test_calibration_requires_completed_failover_for_this_experiment(
    session, monkeypatch, field: str, value: str
) -> None:
    files, expected, progress = session
    event = {**_rds_event(files), field: value}
    monkeypatch.setattr(
        demo.subprocess,
        "run",
        lambda argv, **kwargs: CompletedProcess(argv, 0, stdout=json.dumps({"Events": [event]})),
    )

    verdicts = demo.demo_observations(files, expected, progress, exit_code=0)

    assert verdicts["7.6:verify"][0] == "pass"
    assert verdicts["5.6:verify"][0] == "blocked"


def test_successful_discovery_survives_a_later_demo_failure(session) -> None:
    files, expected, progress = session

    verdicts = demo.demo_observations(files, expected, progress, exit_code=1)

    assert verdicts["3.4:AC-1"][0] == verdicts["3.4:AC-2"][0] == "pass"
    assert verdicts["7.6:verify"][0] == "fail"
    assert verdicts["5.6:verify"][0] == "blocked"


def test_no_pass_for_a_report_showing_an_old_redis_result(session) -> None:
    files, expected, progress = session
    redis = next(
        record
        for path in files
        if (record := parse_record(path.read_bytes())).kind == "experiment" and record.body.target_component == "redis"
    )
    path = Path("site/report/index.html")
    path.write_text(path.read_text().replace(redis.record_id, "01M95KKAG0F1XT0RE00000000Q"))

    verdicts = demo.demo_observations(files, expected, progress, exit_code=0)

    assert verdicts["7.6:verify"][0] == "fail"
    assert verdicts["5.6:verify"][0] == "blocked"
