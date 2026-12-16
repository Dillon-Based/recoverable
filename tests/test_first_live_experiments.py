"""Story 5.5: the committed ledger holds the first live Experiments. Operator only.

Run after the four live runs (docs/operator-guide.md, "First live Experiments"). It reads `evidence/ledger`, not AWS.
A refused run writes no record, so the operator checks that one by its log line.
Set RECOVERABLE_SESSION_RECORDS to this session's record ids to check only those.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.core.model.record import ExperimentRecord
from tests.support.session_records import in_session

LEDGER = Path(__file__).resolve().parent.parent / "evidence" / "ledger"


def _experiments(target: str) -> list[ExperimentRecord]:
    records = [
        r
        for r in in_session(load_records(LEDGER))
        if isinstance(r, ExperimentRecord) and r.body.target_component == target
    ]
    return sorted(records, key=lambda r: r.body.started_at)


def _result(record: ExperimentRecord, business_service: str):
    found = [r for r in record.body.results if r.business_service == business_service]
    assert len(found) == 1, f"record {record.record_id} has {len(found)} {business_service} Results"
    return found[0]


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.covers("5.5:verify")
def test_card_network_passes_make_a_payment_without_aborting() -> None:
    record = _experiments("card-network")[-1]
    result = _result(record, "make-a-payment")
    assert (record.body.mechanism, record.body.aborted, result.passed) == ("stub-switch", False, True)


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.covers("5.5:verify")
def test_forced_abort_is_recorded_and_the_normal_redis_run_follows_it() -> None:
    redis = _experiments("redis")
    aborted = [r for r in redis if r.body.aborted]
    normal = [r for r in redis if not r.body.aborted]
    assert aborted, "no aborted redis record: run `make experiment COMPONENT=redis VARIANT=redis-forced-abort`"
    assert normal, "no normal redis record: run `make experiment COMPONENT=redis`"
    result = _result(aborted[-1], "make-a-payment")
    assert (result.aborted, result.passed) == (True, False)
    assert normal[-1].body.started_at > aborted[-1].body.started_at, "run the forced abort first"
    # Redis recovered: the next Experiment found the payment path working before its own fault.
    after = next(r for r in normal if r.body.started_at > aborted[-1].body.started_at)
    assert after.body.probe_timelines["make-a-payment"][0].ok


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.covers("5.5:verify")
def test_normal_redis_fails_make_a_payment_with_a_measured_recovery() -> None:
    record = next(r for r in reversed(_experiments("redis")) if not r.body.aborted)
    result = _result(record, "make-a-payment")
    timeline = record.body.probe_timelines["make-a-payment"]
    assert (result.passed, result.aborted) == (False, False)
    assert result.disruption_duration_s > result.impact_tolerance_s
    assert timeline[-1].ok, "the timeline must end on a recovered probe"
