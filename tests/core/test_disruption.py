"""Disruption Duration over Probe timelines."""

from __future__ import annotations

import pytest

from recoverable.core.disruption import abort_deadline_s, disruption_duration
from tests.builders import probe_timeline

pytestmark = pytest.mark.p0


@pytest.mark.parametrize(
    ("pattern", "expected", "recovered"),
    [
        ("SSSS", 0.0, True),
        ("SFSSS", 1.0, True),
        ("FSSFSSS", 4.0, True),
        ("FFFSSS", 3.0, True),
        ("SFSS", 3.0, False),  # lower bound: ended_at - first failure
        ("FFFF", 4.0, False),
        ("FSSSFFFFFF", 6.0, False),  # a blip that recovered must not hide the open outage
        ("FSSSFFFSSS", 3.0, True),  # the longest of two recovered outages
        ("FSSSFFFFFFSSS", 6.0, True),
    ],
)
@pytest.mark.covers("5.2:AC-3")
def test_disruption_duration(pattern: str, expected: float, recovered: bool) -> None:
    assert disruption_duration(probe_timeline(pattern), float(len(pattern))) == (expected, recovered)


def test_empty_timeline_rejected() -> None:
    with pytest.raises(ValueError, match="empty"):
        disruption_duration([], 0.0)


@pytest.mark.parametrize(
    ("tolerances", "deadline"),
    [([180.0], 360.0), ([180.0, 400.0], 360.0), ([300.0], 600.0), ([400.0], 600.0)],
)
@pytest.mark.covers("5.2:AC-2")
def test_abort_deadline(tolerances: list[float], deadline: float) -> None:
    assert abort_deadline_s(tolerances) == deadline


def test_abort_deadline_needs_a_tolerance() -> None:
    with pytest.raises(ValueError, match="no Impact Tolerances"):
        abort_deadline_s([])
