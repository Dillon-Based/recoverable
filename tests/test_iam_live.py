"""P0-003 against the applied roles (live), and the simulation script offline."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from scripts.simulate_iam import ROWS, aws_cli, main, simulate

ACCOUNT = "123456789012"


@pytest.mark.live
@pytest.mark.p0
@pytest.mark.covers("1.5:AC-2")
def test_live_simulator_denies_both_roles_and_allows_the_tagged_control() -> None:
    rows = simulate(aws_cli)

    assert [r["id"] for r in rows] == [row_id for row_id, *_ in ROWS]
    assert [f"{r['id']}: {r['decision']}" for r in rows if not r["passed"]] == []


def _fake_runner(decision: str, attached: Sequence[dict] = ()):
    def run(args: Sequence[str]) -> dict:
        responses = {
            "get-caller-identity": {"Account": ACCOUNT},
            "list-attached-role-policies": {"AttachedPolicies": list(attached)},
            "get-role": {"Role": {}},
            "list-role-policies": {"PolicyNames": ["inline"]},
            "get-role-policy": {"PolicyDocument": {"Statement": []}},
            "simulate-custom-policy": {"EvaluationResults": [{"EvalDecision": decision}]},
        }
        return responses[args[1]]

    return run


@pytest.mark.p1
@pytest.mark.covers("1.5:AC-2")
def test_an_unrelated_deny_does_not_pass_a_denial_row() -> None:
    rows = simulate(_fake_runner("explicitDeny"))

    assert {row["id"]: row["passed"] for row in rows} == {row_id: False for row_id, *_ in ROWS}


@pytest.mark.p1
def test_simulation_refuses_a_role_with_an_attached_policy(tmp_path: Path) -> None:
    runner = _fake_runner("implicitDeny", attached=[{"PolicyName": "ReadOnlyAccess"}])

    assert main([str(tmp_path / "iam.json")], runner) == 2


@pytest.mark.p1
@pytest.mark.parametrize("decision", ["allowed", "implicitDeny"])
def test_simulation_fails_when_every_answer_is_the_same(tmp_path: Path, decision: str) -> None:
    """The rows expect both answers, so a blanket allow or deny cannot pass."""
    evidence = tmp_path / "iam.json"

    assert main([str(evidence)], _fake_runner(decision)) == 1
    assert len(json.loads(evidence.read_text())["rows"]) == len(ROWS)
    assert ACCOUNT not in evidence.read_text()


@pytest.mark.p1
def test_simulation_reports_a_failed_call_as_inconclusive(tmp_path: Path) -> None:
    def broken(args: Sequence[str]) -> dict:
        raise RuntimeError("no credentials")

    assert main([str(tmp_path / "iam.json")], broken) == 2
    assert not (tmp_path / "iam.json").exists()
