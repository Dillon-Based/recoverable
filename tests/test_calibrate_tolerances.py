"""The calibration rule over canned recoveries; reads no ledger and no AWS."""

from __future__ import annotations

import pytest

from scripts.calibrate_tolerances import (
    latest_recoveries,
    redis_fault_for,
    redis_window_holds,
    report,
    slowest_recovery,
    suggested_tolerance,
)

PASSING = {"api": 20.0, "payments-svc": 25.0, "ledger-svc": 30.0, "postgres": 100.0, "card-network": 0.0}


@pytest.mark.p2
def test_tolerance_is_one_and_a_half_times_the_slowest_recovery_rounded_up() -> None:
    assert slowest_recovery(PASSING) == 100.0
    assert suggested_tolerance(100.0) == 150
    assert suggested_tolerance(101.0) == 160  # 151.5 rounds up, never down


@pytest.mark.p2
@pytest.mark.parametrize(
    ("tolerance", "redis_fault", "holds"),
    [(150, 240, True), (120, 240, False), (240, 240, False), (130, 240, True), (150, 300, False)],
)
def test_redis_fault_must_sit_strictly_between_tolerance_and_twice_it(
    tolerance: float, redis_fault: float, holds: bool
) -> None:
    assert redis_window_holds(tolerance, redis_fault) is holds


@pytest.mark.p2
def test_a_fast_estate_is_held_at_the_floor_the_one_minute_redis_fault_needs() -> None:
    assert suggested_tolerance(15.0) == 50  # 1.5 x 15 s is 30 s: too short for a 60 s fault
    assert redis_fault_for(50) == 60 and redis_window_holds(50, 60)


@pytest.mark.p2
def test_a_shortened_redis_fault_lands_inside_the_window() -> None:
    for tolerance in (60, 150, 240, 400):
        assert redis_window_holds(tolerance, redis_fault_for(tolerance))


@pytest.mark.p2
def test_latest_non_aborted_record_wins_and_aborted_ones_are_ignored() -> None:
    rows = [
        ("postgres", "2026-12-09T10:00:00", False, 90.0),
        ("postgres", "2026-12-09T11:00:00", False, 100.0),
        ("postgres", "2026-12-09T12:00:00", True, 600.0),
    ]
    assert latest_recoveries(rows) == {"postgres": 100.0}


@pytest.mark.p2
def test_report_names_a_missing_component_and_suggests_otherwise() -> None:
    code, text = report({"api": 20.0}, 240.0)
    assert code == 1 and "payments-svc" in text and "api" not in text

    code, text = report(PASSING, 240.0)
    assert code == 0 and "150 s" in text and "keep it" in text

    code, text = report({**PASSING, "postgres": 200.0}, 240.0)
    assert code == 0 and "300 s" in text and "set it to 330 s" in text
