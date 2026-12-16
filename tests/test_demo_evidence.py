"""Offline coverage of the operator manifest's session and retry behavior."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from recoverable.adapters import live_results
from scripts import demo_evidence as demo

pytestmark = pytest.mark.p1


@pytest.fixture
def session(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("RECOVERABLE_STATE_BUCKET", "bootstrap")
    subprocess.run(["git", "init", "-q"], check=True)
    Path("state").mkdir()
    Path("state/graph.json").write_text("{}")
    Path("source.py").write_text("# original source\n")
    Path("what-if").mkdir()
    Path("what-if/redis-fallback-forecast.json").write_text("{}")
    subprocess.run(["git", "add", "."], check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "baseline"],
        check=True,
    )
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    manifest = checkout / "shared" / "live results.json"
    marker = tmp_path / "launch"
    live_results.record(
        manifest,
        live_results.observed("pytest", ["1.5:AC-2"], "pass", "prior live test", "2026-12-11T12:00:00Z", sha),
        sha,
        "2026-12-11T12:00:00Z",
    )
    estate = SimpleNamespace(identity="lineage 3", status=0, has_resources=True, bucket_ok=True)

    def run_shell(args, *, env, check):
        progress = Path(env["RECOVERABLE_DEMO_EVIDENCE_DIR"])
        if not estate.has_resources:
            return subprocess.CompletedProcess(args, estate.status)
        (progress / "estate").write_text(estate.identity)
        if args[-1] == "demo":
            (progress / "deployed").touch()
            (progress / "probes").write_text(
                '{"service":"make-a-payment","ok":true}\n{"service":"view-balance","ok":true}\n'
            )
            # Real demo output is dirty by design even with a clean source checkout.
            Path("state/graph.json").write_text('{"basis":"state"}')
            Path("what-if/redis-fallback-forecast.json").write_text('{"changed":true}')
            record = Path("evidence/ledger/new-discovery.jsonl")
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text("{}\n")
        else:
            (progress / "state-before").write_text("aws_db_instance.postgres\n")
            if estate.bucket_ok:
                (progress / "bootstrap-ok").touch()
            (progress / "trace-bucket").write_text("deployed-traces")
            (progress / "trace-bucket-removed").touch()
        return subprocess.CompletedProcess(args, estate.status)

    def observations(new_files, expected_graph, progress, exit_code):
        assert expected_graph == "{}"
        if exit_code:
            return {demo.COMBINED: ("fail", "Demo failed.")}
        assert new_files == [Path("evidence/ledger/new-discovery.jsonl")]
        return {demo.COMBINED: ("pass", "New record and report verified."), "3.4:AC-2": ("pass", "New stamp verified.")}

    monkeypatch.setattr(
        demo,
        "subprocess",
        SimpleNamespace(
            run=run_shell, check_output=subprocess.check_output, CalledProcessError=subprocess.CalledProcessError
        ),
    )
    monkeypatch.setattr(demo, "demo_observations", observations)
    # The account listings have their own tests; here they must never reach a real CLI.
    monkeypatch.setattr(demo, "survivor_observations", lambda: {"1.2:AC-4": ("pass", "Gone.")})

    def run(command):
        return demo.run(command, manifest, marker)

    def results():
        return {row["requirement_id"]: row for row in json.loads(manifest.read_text())["results"]}

    return run, results, estate, sha, manifest


def test_demo_and_teardown_complete_one_session_and_keep_pytest_rows(session):
    run, results, _, sha, _ = session
    assert run("demo") == 0
    assert results()[live_results.requirement_id(demo.COMBINED)]["status"] == "blocked"

    assert run("down") == 0

    rows = results()
    assert {row["source_sha"] for row in rows.values()} == {sha}
    for criterion in (
        "1.5:AC-2",
        "1.1:AC-1",
        "1.1:AC-3",
        "1.9:AC-4",
        "1.10:AC-1",
        "1.2:AC-4",
        "3.4:AC-2",
        demo.COMBINED,
    ):
        assert rows[live_results.requirement_id(criterion)]["status"] == "pass"


def test_failed_teardown_keeps_status_and_retry_replaces_the_failure(session):
    run, results, estate, _, _ = session
    assert run("demo") == 0
    estate.status = 2

    assert run("down") == 2
    assert results()[live_results.requirement_id(demo.COMBINED)]["status"] == "fail"

    estate.status = 0
    assert run("down") == 0
    assert results()[live_results.requirement_id(demo.COMBINED)]["status"] == "pass"


@pytest.mark.parametrize("reason", ["changed-estate", "no-op", "different-source", "missing-bootstrap-proof"])
def test_unverified_teardown_cannot_complete_demo(session, reason):
    run, results, estate, _, _ = session
    assert run("demo") == 0
    if reason == "changed-estate":
        estate.identity = "another-lineage 1"
    elif reason == "no-op":
        estate.has_resources = False
    elif reason == "different-source":
        Path("source.py").write_text("# edited during demo\n")
    else:
        estate.bucket_ok = False

    assert run("down") == 0

    assert results()[live_results.requirement_id(demo.COMBINED)]["status"] == "blocked"


def test_dirty_source_cannot_be_attributed_to_head(session):
    run, results, _, _, _ = session
    Path("source.py").write_text("# not committed\n")

    assert run("demo") == 0

    assert results()[live_results.requirement_id("1.1:AC-1")]["source_sha"] == ""


def test_unreadable_manifest_session_cannot_skip_destroy(session):
    run, _, _, _, manifest = session
    manifest.with_suffix(".demo-session.json").mkdir()

    assert run("down") == 0


def test_early_failure_replaces_earlier_passes_for_the_attempted_command(session):
    run, results, estate, _, _ = session
    assert run("demo") == run("down") == 0
    estate.has_resources = False
    estate.status = 3

    assert run("demo") == run("down") == 3

    rows = results()
    assert rows[live_results.requirement_id("1.1:AC-1")]["status"] == "blocked"
    for criterion in (demo.COMBINED, "1.1:AC-3", "1.9:AC-4", "1.10:AC-1"):
        assert rows[live_results.requirement_id(criterion)]["status"] == "fail"


def test_the_last_runs_uncommitted_outputs_do_not_blank_the_next_run(session):
    run, results, _, sha, _ = session
    assert run("demo") == run("down") == 0
    # The first run's record stays, uncommitted; the fake demo reuses its name for the new one.
    Path("evidence/ledger/new-discovery.jsonl").rename("evidence/ledger/first-discovery.jsonl")

    assert run("demo") == 0

    assert results()[live_results.requirement_id("1.1:AC-1")]["source_sha"] == sha
