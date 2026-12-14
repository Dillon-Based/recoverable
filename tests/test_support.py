"""The test support layer is itself deterministic: builders, ids, timelines.

These double as the reference examples for fixtures, parametrize and
builder overrides that later epics copy.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime

import pytest

from tests import builders
from tests.support.ids import ulid_at

ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


@pytest.mark.p3
def test_new_id_yields_time_ordered_ulids_that_repeat_across_runs(
    new_id: Callable[[], str],
) -> None:
    first, second = new_id(), new_id()

    assert ULID.match(first)
    assert first < second
    assert first == ulid_at(1_796_644_800_000, 1)  # 2026-12-07T12:00:00Z, sequence 1


@pytest.mark.p3
def test_as_of_is_a_fixed_utc_instant(as_of: datetime) -> None:
    assert as_of.isoformat() == "2026-12-07T12:00:00+00:00"


@pytest.mark.p3
@pytest.mark.parametrize(
    ("service_id", "expect_status"),
    [("make-a-payment", (201, 202)), ("view-balance", (200,))],
)
def test_business_service_defaults_follow_the_catalog_decisions(
    service_id: str, expect_status: tuple[int, ...]
) -> None:
    service = builders.business_service(service_id)

    assert service.probe.expect_status == expect_status
    assert service.probe.timeout_s == 1.0
    assert service.impact_tolerance.seconds == 180.0


@pytest.mark.p3
def test_overrides_replace_only_the_named_field() -> None:
    service = builders.business_service("view-balance", impact_tolerance_s=30.0)

    assert service.impact_tolerance.seconds == 30.0
    assert service.entry_point == "api"


@pytest.mark.p3
def test_probe_timeline_expands_one_sample_per_step() -> None:
    timeline = builders.probe_timeline("SFS", step_s=1.0)

    assert timeline == [
        {"offset_s": 0.0, "ok": True, "status": 200},
        {"offset_s": 1.0, "ok": False, "status": None},
        {"offset_s": 2.0, "ok": True, "status": 200},
    ]


@pytest.mark.p3
def test_probe_timeline_rejects_unknown_symbols() -> None:
    with pytest.raises(ValueError, match="only S and F"):
        builders.probe_timeline("SXS")
