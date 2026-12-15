"""`adapters.conftest`: the real Conftest over the shipped Policies."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from recoverable.adapters import conftest as adapter
from recoverable.adapters.conftest import ConftestError, ConftestEvaluator, ConftestMissing, evaluate
from recoverable.core.policy_input import PolicyFinding, PolicyResults, TierResult
from tests.builders import component

ROOT = Path(__file__).resolve().parents[2]
POLICIES = ROOT / "policies"
GRAPH = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))

pytestmark = pytest.mark.p1


def _document(added_third_party: bool) -> dict:
    proposed = json.loads(json.dumps(GRAPH))
    if added_third_party:
        proposed["components"].append(component("ledger-api", third_party=True))
    return {"as_of": "2026-12-07T12:00:00Z", "base": GRAPH, "proposed": proposed, "catalog": {}}


def _input(added_third_party: bool) -> bytes:
    return json.dumps(_document(added_third_party)).encode()


@pytest.mark.covers("11.1:verify")
def test_added_third_party_is_a_finding_and_the_exit_code_is_ignored():
    assert evaluate(_input(True), POLICIES) == PolicyResults(
        (PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component ledger-api"),), ()
    )


@pytest.mark.covers("11.1:verify")
def test_nothing_added_is_no_finding():
    assert evaluate(_input(False), POLICIES) == PolicyResults((), ())


TIER_DATA = yaml.safe_load((POLICIES / "change-risk-tier.yaml").read_text(encoding="utf-8"))
POSTGRES_REPLACE = {
    "address": "aws_db_instance.postgres",
    "type": "aws_db_instance",
    "component": "postgres",
    "action": "replace",
}


def test_the_tier_result_comes_out_of_deny_beside_the_findings_with_its_tier_and_signals():
    document = {**_document(True), "planned_changes": [POSTGRES_REPLACE], "change_risk_tier": TIER_DATA}

    results = evaluate(json.dumps(document).encode(), POLICIES)

    assert results.findings == (
        PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component ledger-api"),
    )
    assert results.tiers == (
        TierResult(
            "2.0.0",
            "high",
            (
                {
                    "id": "irreversible-change",
                    "message": "replace of aws_db_instance.postgres on Component postgres destroys its data, "
                    "so reverting the change does not restore it",
                },
                {
                    "id": "stateful-replace",
                    "message": "replace of stateful aws_db_instance.postgres on Component postgres",
                },
                {
                    "id": "third-party-added",
                    "message": "added Third-Party Component ledger-api",
                },
            ),
        ),
    )


def test_the_tier_policy_gives_no_result_without_tier_data_and_the_policy_dir_holds_no_data():
    document = {**_document(False), "planned_changes": [POSTGRES_REPLACE], "change_risk_tier": None}
    assert evaluate(json.dumps(document).encode(), POLICIES).tiers == ()


def _tier_output(metadata: dict) -> str:
    return json.dumps([{"failures": [{"msg": "Change Risk Tier high", "metadata": metadata}]}])


def test_tier_results_are_read_and_their_signals_sorted():
    signals = [{"id": "b", "message": "2"}, {"id": "a", "message": "1"}]
    metadata = {"policy_id": "change-risk-tier", "version": "1.0.0", "tier": "high", "signals": signals}
    assert adapter._parse(_tier_output(metadata)) == PolicyResults(
        (), (TierResult("1.0.0", "high", ({"id": "a", "message": "1"}, {"id": "b", "message": "2"})),)
    )


@pytest.mark.parametrize(
    "metadata",
    [
        {"version": "1.0.0", "tier": "severe", "signals": []},
        {"version": "", "tier": "low", "signals": []},
        {"version": "1.0.0", "tier": "low"},
        {"version": "1.0.0", "tier": "low", "signals": [{"id": "a"}]},
        {"version": "1.0.0", "tier": "low", "signals": ["a"]},
    ],
    ids=["bad-tier", "no-version", "no-signals", "signal-without-message", "signal-not-object"],
)
def test_malformed_tier_results_are_rejected(metadata):
    with pytest.raises(ConftestError, match="change-risk-tier"):
        adapter._parse(_tier_output({"policy_id": "change-risk-tier", **metadata}))


@pytest.mark.covers("11.1:verify")
def test_the_evaluator_runs_the_policies_it_was_given_over_the_policy_input_document():
    assert ConftestEvaluator(POLICIES)(_document(True)) == evaluate(_input(True), POLICIES)
    with pytest.raises(ConftestError):
        ConftestEvaluator(ROOT / "no-such-policies")(_document(True))


@pytest.mark.covers("11.1:verify")
def test_missing_conftest_is_named(monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(ConftestMissing, match="conftest"):
        evaluate(_input(True), POLICIES)


@pytest.mark.covers("11.1:verify")
def test_unusable_policies_folder_raises(tmp_path):
    with pytest.raises(ConftestError):
        evaluate(_input(True), tmp_path / "nope")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "x.rego").write_text("package x\nthis is not rego {{{", encoding="utf-8")
    with pytest.raises(ConftestError):
        evaluate(_input(True), bad)


@pytest.mark.covers("11.1:verify")
@pytest.mark.parametrize(
    "stdout",
    [
        "not json",
        '{"a": 1}',
        '[{"failures": [{"msg": "m", "metadata": {"policy_id": "p", "version": "1"}}]}]',
        '[{"failures": [{"msg": "m"}]}]',
    ],
)
def test_malformed_output_is_rejected(stdout):
    with pytest.raises(ConftestError):
        adapter._parse(stdout)
