"""`adapters.conftest`: the real Conftest over the shipped Policies."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from recoverable.adapters import conftest as adapter
from recoverable.adapters.conftest import ConftestError, ConftestEvaluator, ConftestMissing, evaluate
from recoverable.core.policy_input import PolicyFinding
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
    assert evaluate(_input(True), POLICIES) == (
        PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component ledger-api"),
    )


@pytest.mark.covers("11.1:verify")
def test_nothing_added_is_no_finding():
    assert evaluate(_input(False), POLICIES) == ()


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
