"""The pure demo-tag guardrail decision."""

from __future__ import annotations

import pytest

from recoverable.core.guardrail import DEMO_TAG, guardrail_decision

pytestmark = pytest.mark.p0

TAGGED = {DEMO_TAG: "true"}


def test_allows_tagged_single_component() -> None:
    decision = guardrail_decision(["redis"], "redis", {"redis": TAGGED, "/p": TAGGED})
    assert decision.allowed and decision.reasons == ()


@pytest.mark.covers("5.2:AC-1")
def test_reports_every_reason() -> None:
    decision = guardrail_decision(
        ["redis", "api"], "redis", {"redis": {}, "/p": {DEMO_TAG: "false"}}
    )
    assert not decision.allowed
    assert len(decision.reasons) == 3
    assert any("'redis'" in r for r in decision.reasons)
    assert any("'/p'" in r for r in decision.reasons)


def test_missing_target_tags_refuse() -> None:
    assert not guardrail_decision(["redis"], "redis", {}).allowed


def test_single_component_must_be_the_target() -> None:
    decision = guardrail_decision(["api"], "redis", {"redis": TAGGED})
    assert not decision.allowed and "not the target" in decision.reasons[0]
