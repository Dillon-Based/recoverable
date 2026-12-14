"""The FIS spike's verdict over saved probe logs and `fis get-experiment` JSON."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts.fis_spike_verdict import evaluate, main

ACTION_START = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
ACTION_SECONDS = 120
LOG_SECONDS = range(-30, ACTION_SECONDS + 60)


def _log(failed_seconds=(), seconds=LOG_SECONDS) -> str:
    """One `recoverable probe` line per second, offset from the action start."""
    lines = []
    for second in seconds:
        started = (ACTION_START + timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        status, detail = ("FAILURE", "timed out") if second in failed_seconds else ("SUCCESS", "HTTP 201")
        lines.append(f"{status} http://alb.invalid/payments: {started} {detail}")
    return "\n".join(lines) + "\n"


def _experiment(status="completed", action_times=True) -> dict:
    action = {"state": {"status": status, "reason": "action reason"}}
    if action_times:
        # The CLI prints offsets, not `Z`, and not necessarily UTC.
        action["startTime"] = "2026-12-08T05:00:00.000000-05:00"
        action["endTime"] = "2026-12-08T05:02:00.000000-05:00"
    return {
        "experiment": {
            "id": "EXPexample",
            "state": {"status": status, "reason": "experiment reason"},
            "actions": {"blackhole-redis": action},
        }
    }


@pytest.mark.p2
@pytest.mark.covers("1.3:AC-1")
def test_failures_inside_the_window_then_recovery_works() -> None:
    assert evaluate(_log(failed_seconds=range(5, 15)), _log(), _experiment()) == []


@pytest.mark.p2
def test_experiment_that_did_not_complete_is_not_proven() -> None:
    problems = evaluate(_log(failed_seconds=range(5, 100)), _log(), _experiment(status="failed"))

    assert problems == ["experiment state is 'failed', not 'completed'"]


@pytest.mark.p2
@pytest.mark.parametrize(
    "failed_seconds",
    [
        range(5, 14),
        [*range(5, 14), *range(15, 24)],
        range(-9, 1),
    ],
    ids=["nine-in-a-row", "two-broken-runs", "run-mostly-before-the-action"],
)
def test_fewer_than_ten_consecutive_failures_in_the_window_is_not_proven(failed_seconds) -> None:
    problems = evaluate(_log(failed_seconds=failed_seconds), _log(), _experiment())

    assert len(problems) == 1
    assert "consecutive payment failures" in problems[0]


@pytest.mark.p2
@pytest.mark.parametrize(
    ("control_failures", "proven"),
    [(6, True), (7, False)],
    ids=["just-above-95-percent", "just-below-95-percent"],
)
def test_control_probe_needs_95_percent_success_in_the_window(control_failures, proven) -> None:
    control = _log(failed_seconds=range(20, 20 + control_failures))

    problems = evaluate(_log(failed_seconds=range(5, 60)), control, _experiment())

    assert (problems == []) is proven
    assert proven or "control probe" in problems[0]


@pytest.mark.p2
def test_control_probe_silent_in_the_window_is_not_proven() -> None:
    problems = evaluate(_log(failed_seconds=range(5, 60)), _log(seconds=range(-30, 0)), _experiment())

    assert problems == ["control probe has no samples in the action window"]


@pytest.mark.p2
@pytest.mark.parametrize(
    "payment_log",
    [
        _log(failed_seconds=[*range(5, 60), LOG_SECONDS[-1]]),
        _log(failed_seconds=range(5, 60), seconds=range(-30, ACTION_SECONDS + 5)),
    ],
    ids=["last-probe-failed", "probe-stopped-before-ten-post-action-samples"],
)
@pytest.mark.covers("1.3:AC-1")
def test_last_ten_payment_probes_must_succeed_after_the_action(payment_log) -> None:
    problems = evaluate(payment_log, _log(), _experiment())

    assert len(problems) == 1
    assert "last 10 payment probes" in problems[0]


@pytest.mark.p2
def test_experiment_whose_action_never_ran_is_not_proven() -> None:
    problems = evaluate(_log(), _log(), _experiment(status="failed", action_times=False))

    assert "the action has no start and end time" in problems


@pytest.mark.p2
@pytest.mark.parametrize(
    ("failed_seconds", "exit_code", "expected"),
    [
        (range(5, 60), 0, ["VERDICT: WORKS", "EXPexample"]),
        (
            (),
            1,
            ["VERDICT: NOT PROVEN", "EXPexample", "completed", "experiment reason", "action reason", "ssm says no"],
        ),
    ],
    ids=["works", "not-proven"],
)
def test_saved_files_can_be_judged_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], failed_seconds, exit_code, expected
) -> None:
    (tmp_path / "payment.log").write_text(_log(failed_seconds=failed_seconds), encoding="utf-8")
    (tmp_path / "control.log").write_text(_log(), encoding="utf-8")
    (tmp_path / "experiment.json").write_text(json.dumps(_experiment()), encoding="utf-8")
    (tmp_path / "ssm-invocations.json").write_text("ssm says no", encoding="utf-8")

    assert main([str(tmp_path)]) == exit_code

    output = capsys.readouterr().out
    assert all(text in output for text in expected)
