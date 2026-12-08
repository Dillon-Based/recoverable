"""Ask the IAM policy simulator what the applied CI roles may do (P0-003). Read-only.

    uv run python scripts/simulate_iam.py [EVIDENCE_JSON]

Needs the applied bootstrap layer and operator credentials that allow
`iam:SimulatePrincipalPolicy`; no estate. Writes every row, with account ids
replaced, to test-results/iam-simulation.json. Exit 0 when every decision is the
expected one, 1 when any is not, 2 when an AWS call failed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

DEFAULT_EVIDENCE = Path("test-results/iam-simulation.json")
DEMO_RESOURCE_TAG = "aws:ResourceTag/recoverable:demo"
DEMO_REQUEST_TAG = "aws:RequestTag/recoverable:demo"
SCRUBBED_ACCOUNT_ID = "000000000000"

# (row id, role, action, resource, demo-tag context keys, expected to be allowed)
ROWS = (
    ("check-cannot-inject", "recoverable-check", "fis:StartExperiment",
     "fis:{account}:experiment-template/EXTsimulated", (DEMO_RESOURCE_TAG,), False),
    ("untagged-template", "recoverable-experiment", "fis:StartExperiment",
     "fis:{account}:experiment-template/EXTsimulated", (), False),
    ("tagged-template", "recoverable-experiment", "fis:StartExperiment",
     "fis:{account}:experiment-template/EXTsimulated", (DEMO_RESOURCE_TAG,), True),
    ("untagged-experiment", "recoverable-experiment", "fis:StartExperiment",
     "fis:{account}:experiment/EXPsimulated", (), False),
    ("tagged-experiment", "recoverable-experiment", "fis:StartExperiment",
     "fis:{account}:experiment/EXPsimulated", (DEMO_REQUEST_TAG,), True),
    ("untagged-task", "recoverable-experiment", "ecs:StopTask",
     "ecs:{account}:task/recoverable-demo/simulated", (), False),
    ("tagged-task", "recoverable-experiment", "ecs:StopTask",
     "ecs:{account}:task/recoverable-demo/simulated", (DEMO_RESOURCE_TAG,), True),
)

# Runs `aws <args>` and returns the parsed JSON.
Runner = Callable[[Sequence[str]], dict]


def aws_cli(args: Sequence[str]) -> dict:
    command = ["aws", *args, "--output", "json", "--no-cli-auto-prompt"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"`aws {' '.join(args[:2])}` failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def simulate(runner: Runner) -> list[dict]:
    account = runner(["sts", "get-caller-identity"])["Account"]
    results = []
    for row_id, role, action, resource, tags, expect_allowed in ROWS:
        service, rest = resource.format(account=account).split(":", 1)
        arn = f"arn:aws:{service}:us-east-1:{rest}"
        args = ["iam", "simulate-principal-policy",
                "--policy-source-arn", f"arn:aws:iam::{account}:role/{role}",
                "--action-names", action, "--resource-arns", arn]
        if tags:
            entries = [{"ContextKeyName": key, "ContextKeyValues": ["true"],
                        "ContextKeyType": "string"} for key in tags]
            args += ["--context-entries", json.dumps(entries)]
        decision = runner(args)["EvaluationResults"][0]["EvalDecision"]
        results.append({
            "id": row_id, "role": role, "action": action,
            "resource": arn.replace(account, SCRUBBED_ACCOUNT_ID),
            "demo_tag_context": list(tags),
            "expected": "allowed" if expect_allowed else "denied",
            "decision": decision,
            "passed": (decision == "allowed") is expect_allowed,
        })
    return results


def main(argv: Sequence[str] = (), runner: Runner = aws_cli) -> int:
    evidence = Path(argv[0]) if argv else DEFAULT_EVIDENCE
    try:
        rows = simulate(runner)
    except (RuntimeError, OSError) as error:
        print(f"IAM simulation could not finish.\n{error}", file=sys.stderr)
        return 2
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({"rows": rows}, indent=2) + "\n")
    for row in rows:
        print(f"{'ok  ' if row['passed'] else 'FAIL'} {row['id']}: expected {row['expected']}, got {row['decision']}")
    print(f"Evidence: {evidence}")
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
