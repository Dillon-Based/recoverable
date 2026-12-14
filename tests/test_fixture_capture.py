"""Offline checks for staging the captured fixture corpus."""

import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "capture_fixtures", Path(__file__).resolve().parents[1] / "scripts/capture-fixtures.py"
)
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)


def inputs(path):
    data = {
        "estate": {"planned_values": {"root_module": {"resources": []}}, "prior_state": {"name": "caller"}},
        "untagged": {
            "planned_values": {"root_module": {"resources": [{"type": "aws_s3_bucket", "values": {"tags": None}}]}}
        },
        "state": {
            "resources": [
                {
                    "type": "aws_ssm_parameter",
                    "instances": [
                        {
                            "attributes": {"value": "secret-value"},
                            "sensitive_attributes": [[{"type": "get_attr", "value": "value"}]],
                        }
                    ],
                }
            ]
        },
        "trace": {
            "resourceSpans": [{"value": "secret-value", "account": "123456789012", "revoke_rules_on_delete": "keep"}]
        },
    }
    for name, value in data.items():
        (path / f"{name}.json").write_text(json.dumps(value))


@pytest.mark.p1
@pytest.mark.covers("1.11:AC-1")
def test_publishes_complete_scrubbed_corpus_and_preserves_other_files(tmp_path):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    dest = tmp_path / "fixtures"
    dest.mkdir()
    (dest / "other").write_text("unchanged")
    capture.publish(source, dest)
    assert (dest / "other").read_text() == "unchanged"
    assert all((dest / path).is_file() for path in capture.OUTPUTS.values())
    assert "prior_state" not in (dest / "estate/plan.json").read_text()
    assert "secret-value" not in (dest / "estate/trace.json").read_text()
    assert "000000000000" in (dest / "estate/trace.json").read_text()
    assert capture.fixture_leaks(dest) == []


@pytest.mark.p1
@pytest.mark.parametrize("failure", ["missing", "scan", "empty_trace"])
@pytest.mark.covers("1.11:AC-2", "1.11:AC-3")
def test_failure_does_not_replace_existing_corpus(tmp_path, monkeypatch, failure):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    dest = tmp_path / "fixtures"
    (dest / "estate").mkdir(parents=True)
    old = dest / "estate/plan.json"
    old.write_text("old")
    if failure == "missing":
        (source / "state.json").unlink()
    elif failure == "scan":
        monkeypatch.setattr(capture, "fixture_leaks", lambda _: ["unsafe fixture"])
    else:
        (source / "trace.json").write_text("{}")
    with pytest.raises((OSError, ValueError)):
        capture.publish(source, dest)
    assert old.read_text() == "old"
    assert not (dest / "estate/state.json").exists()


@pytest.mark.p1
@pytest.mark.parametrize(
    ("fail_at", "plans", "state_pull", "list_objects"),
    [("none", 2, True, True), ("plan", 1, False, False), ("state", 2, True, False), ("trace", 2, True, True)],
)
@pytest.mark.covers("1.11:AC-1", "1.11:AC-2", "1.11:AC-3")
def test_capture_shell_isolates_plans_and_stops_before_publishing_on_failure(
    tmp_path, fail_at, plans, state_pull, list_objects
):
    import os
    import shutil
    import subprocess

    root = tmp_path / "checkout"
    for directory in ("scripts", "infra/estate", "tests/fixture_sources/untagged", "tests/fixtures"):
        (root / directory).mkdir(parents=True)
    project = Path(__file__).resolve().parents[1]
    shutil.copy(project / "scripts/plan-fixture.sh", root / "scripts")
    for name in ("main.tf", "dummy.sh", ".terraform.lock.hcl"):
        (root / "infra/estate" / name).write_text("")
    fixture_module = root / "tests/fixture_sources/untagged"
    (fixture_module / "main.tf").write_text("")
    (fixture_module / ".terraform.lock.hcl").write_text("untagged fixture lock")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "commands"
    fake = """#!/bin/sh
printf '%s\\n' "$0 $*" >> "$CALL_LOG"
case "$*" in
  *"/untagged init "*)
    module=${1#-chdir=}
    [ "$(cat "$module/.terraform.lock.hcl")" = "untagged fixture lock" ] || exit 1
    ;;
  *" plan "*) [ "$FAIL_AT" != plan ] || exit 1 ;;
  *" show "*) printf '{}' ;;
  *" state pull"*) [ "$FAIL_AT" != state ] || exit 1; printf '{}' ;;
  *" output "*) printf 'bucket' ;;
  *"list-objects-v2"*) [ "$FAIL_AT" != trace ] || exit 1; printf '{}' ;;
  *"select-trace"*) printf 'traces/object' ;;
esac
"""
    for name in ("terraform", "aws", "uv"):
        path = bin_dir / name
        path.write_text(fake)
        path.chmod(0o755)
    env = dict(
        os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", CALL_LOG=str(log), FAIL_AT=fail_at, TMPDIR=str(tmp_path)
    )
    result = subprocess.run(["bash", str(root / "scripts/plan-fixture.sh")], env=env, capture_output=True)
    calls = log.read_text()
    assert (result.returncode == 0) == (fail_at == "none")
    assert ("publish" in calls) == (fail_at == "none")
    assert calls.count("-refresh=false") == plans
    assert ("-chdir=infra/estate state pull" in calls) == state_pull
    assert ("list-objects-v2" in calls) == list_objects
    assert not list(tmp_path.glob("tmp.*"))


@pytest.mark.p1
def test_short_ssm_setting_keeps_unrelated_words(tmp_path):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    state = json.loads((source / "state.json").read_text())
    state["resources"][0]["instances"][0]["attributes"].update(
        {"name": "/recoverable/card-network/mode", "type": "String", "value": "ok"}
    )
    (source / "state.json").write_text(json.dumps(state))
    trace = json.loads((source / "trace.json").read_text())
    trace["resourceSpans"][0]["mode"] = "mode=ok_enabled"
    (source / "trace.json").write_text(json.dumps(trace))
    dest = tmp_path / "fixtures"
    dest.mkdir()
    capture.publish(source, dest)
    result = json.loads((dest / "estate/trace.json").read_text())
    assert result["resourceSpans"][0]["revoke_rules_on_delete"] == "keep"
    assert result["resourceSpans"][0]["mode"] == "mode=ok_enabled"
    captured_state = json.loads((dest / "estate/state.json").read_text())
    assert captured_state["resources"][0]["instances"][0]["attributes"]["value"] == "[REDACTED]"


@pytest.mark.p1
@pytest.mark.covers("1.11:AC-2")
def test_publication_failure_restores_backups_without_writing_them(tmp_path, monkeypatch):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    dest = tmp_path / "fixtures"
    (dest / "estate").mkdir(parents=True)
    for path in capture.OUTPUTS.values():
        (dest / path).write_text("previous " + path)
    real_replace = capture.os.replace
    calls = 0

    def fail_second(source_path, target_path):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk full")
        return real_replace(source_path, target_path)

    monkeypatch.setattr(capture.os, "replace", fail_second)
    with pytest.raises(OSError, match="disk full"):
        capture.publish(source, dest)
    for path in capture.OUTPUTS.values():
        assert (dest / path).read_text() == "previous " + path


@pytest.mark.p1
def test_failed_rollback_preserves_backups_for_manual_recovery(tmp_path, monkeypatch):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    dest = tmp_path / "fixtures"
    (dest / "estate").mkdir(parents=True)
    (dest / "estate/plan.json").write_text("previous")
    real_replace = capture.os.replace
    calls = 0

    def fail_after_first(source_path, target_path):
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise OSError("permission lost")
        return real_replace(source_path, target_path)

    monkeypatch.setattr(capture.os, "replace", fail_after_first)
    with pytest.raises(OSError, match="manual recovery required"):
        capture.publish(source, dest)
    [stage] = tmp_path.glob(".fixture-stage-*")
    assert (stage / "backup/estate/plan.json").read_text() == "previous"


@pytest.mark.p1
def test_short_actual_secret_is_removed_even_inside_copies(tmp_path):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    state = json.loads((source / "state.json").read_text())
    state["resources"][0]["instances"][0]["attributes"]["value"] = "ok"
    (source / "state.json").write_text(json.dumps(state))
    trace = json.loads((source / "trace.json").read_text())
    trace["resourceSpans"][0]["mode"] = "mode=ok_enabled"
    (source / "trace.json").write_text(json.dumps(trace))
    dest = tmp_path / "fixtures"
    dest.mkdir()
    capture.publish(source, dest)
    result = json.loads((dest / "estate/trace.json").read_text())
    assert result["resourceSpans"][0]["mode"] == "mode=[REDACTED]_enabled"


@pytest.mark.p1
@pytest.mark.covers("1.11:AC-2")
def test_interruption_during_publication_rolls_back(tmp_path, monkeypatch):
    source = tmp_path / "raw"
    source.mkdir()
    inputs(source)
    dest = tmp_path / "fixtures"
    (dest / "estate").mkdir(parents=True)
    (dest / "estate/plan.json").write_text("previous")
    real_replace = capture.os.replace
    calls = 0

    def interrupt(source_path, target_path):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt()
        return real_replace(source_path, target_path)

    monkeypatch.setattr(capture.os, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        capture.publish(source, dest)
    assert (dest / "estate/plan.json").read_text() == "previous"
    assert not (dest / "estate/untagged-plan.json").exists()
