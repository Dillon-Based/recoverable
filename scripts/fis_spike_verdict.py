"""Judge one FIS spike run from its saved files.

    uv run python scripts/fis_spike_verdict.py test-results/fis-spike/<run>

Exit 0 means WORKS; exit 1 means NOT PROVEN. It does not say whether FIS or our
setup is at fault.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

FAILURE_RUN = 10
CONTROL_MIN_PERCENT = 95
RECOVERY_RUN = 10

# `recoverable probe` output: status, target, UTC time the request started, detail.
PROBE_LINE = re.compile(r"^(SUCCESS|FAILURE) \S+: (\d{4}-\d{2}-\d{2}T[\d:.]+Z) ")


def parse_probe_log(text: str) -> list[tuple[datetime, bool]]:
    """(request start, succeeded) per probe line; any other line is ignored."""
    matches = (PROBE_LINE.match(line) for line in text.splitlines())
    return [(datetime.fromisoformat(m[2]), m[1] == "SUCCESS") for m in matches if m]


def _time(value: str | float) -> datetime:
    # The AWS CLI prints ISO 8601, or epoch seconds with cli_timestamp_format=wire.
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    return datetime.fromtimestamp(value, UTC)


def action_window(experiment: dict) -> tuple[datetime, datetime] | None:
    """Start and end of the template's single action, or None if it never ran."""
    for action in experiment["experiment"].get("actions", {}).values():
        if action.get("startTime") and action.get("endTime"):
            return _time(action["startTime"]), _time(action["endTime"])
    return None


def _longest_failure_run(samples: list[tuple[datetime, bool]]) -> int:
    longest = current = 0
    for _, ok in samples:
        current = 0 if ok else current + 1
        longest = max(longest, current)
    return longest


def evaluate(payment_log: str, control_log: str, experiment: dict) -> list[str]:
    """Every WORKS condition that does not hold; an empty list means WORKS."""
    problems = []
    status = experiment["experiment"]["state"]["status"]
    if status != "completed":
        problems.append(f"experiment state is '{status}', not 'completed'")
    window = action_window(experiment)
    if window is None:
        return [*problems, "the action has no start and end time"]
    start, end = window
    payments = parse_probe_log(payment_log)

    run = _longest_failure_run([s for s in payments if start <= s[0] <= end])
    if run < FAILURE_RUN:
        problems.append(
            f"{run} consecutive payment failures in the action window; need {FAILURE_RUN}"
        )

    control = [ok for at, ok in parse_probe_log(control_log) if start <= at <= end]
    if not control:
        problems.append("control probe has no samples in the action window")
    elif sum(control) * 100 < CONTROL_MIN_PERCENT * len(control):
        problems.append(
            f"control probe succeeded {sum(control)}/{len(control)} in the action window; "
            f"need {CONTROL_MIN_PERCENT}%"
        )

    last = payments[-RECOVERY_RUN:]
    recovered = sum(1 for at, ok in last if ok and at > end)
    if recovered < RECOVERY_RUN:
        problems.append(
            f"only {recovered} of the last {RECOVERY_RUN} payment probes succeeded after the action"
        )
    return problems


def _reasons(experiment: dict) -> list[str]:
    body = experiment["experiment"]
    states = {"experiment": body["state"]}
    states.update({f"action {name}": a.get("state", {}) for name, a in body.get("actions", {}).items()})
    return [f"{name}: {json.dumps(state)}" for name, state in states.items()]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: fis_spike_verdict.py LOG_DIR", file=sys.stderr)
        return 2
    log_dir = Path(args[0])
    experiment = json.loads((log_dir / "experiment.json").read_text(encoding="utf-8"))
    problems = evaluate(
        (log_dir / "payment.log").read_text(encoding="utf-8"),
        (log_dir / "control.log").read_text(encoding="utf-8"),
        experiment,
    )
    body = experiment["experiment"]
    print(f"experiment {body['id']}: {body['state']['status']}")
    if not problems:
        print("VERDICT: WORKS - payments failed during the action and succeeded after it")
        return 0
    print("VERDICT: NOT PROVEN")
    for problem in problems:
        print(f"  failed: {problem}")
    for reason in _reasons(experiment):
        print(f"  {reason}")
    ssm = log_dir / "ssm-invocations.json"
    print("SSM invocations:")
    print(ssm.read_text(encoding="utf-8") if ssm.exists() else "  none saved")
    return 1


if __name__ == "__main__":
    sys.exit(main())
