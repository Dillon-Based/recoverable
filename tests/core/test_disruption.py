"""Disruption Duration over Probe timelines."""

from __future__ import annotations

import pytest

from recoverable.core.disruption import disruption_duration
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
    ],
)
def test_disruption_duration(pattern: str, expected: float, recovered: bool) -> None:
    assert disruption_duration(probe_timeline(pattern), float(len(pattern))) == (expected, recovered)
