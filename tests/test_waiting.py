"""`tests/support/waiting.py`, with a clock that moves only when a helper pauses."""

from __future__ import annotations

import pytest

from tests.support.waiting import ticks, wait_until

pytestmark = pytest.mark.p2


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.now += seconds


def test_wait_until_returns_the_first_truthy_result() -> None:
    clock, answers = _Clock(), iter([None, None, "ready"])

    assert wait_until(lambda: next(answers), timeout_s=10, clock=clock, pause=clock.pause) == "ready"
    assert clock.now == 2.0


def test_wait_until_gives_back_the_falsy_result_at_the_deadline() -> None:
    clock = _Clock()

    assert wait_until(lambda: 0, timeout_s=3, clock=clock, pause=clock.pause) == 0
    assert clock.now == 3.0


def test_ticks_keeps_a_fixed_rate_without_bursting_after_a_slow_step() -> None:
    clock, seen = _Clock(), []

    for elapsed in ticks(3.0, 0.5, clock=clock, pause=clock.pause):
        seen.append(elapsed)
        clock.now += 1.2 if len(seen) == 2 else 0.1

    assert seen == pytest.approx([0.0, 0.5, 1.7, 2.2, 2.7])
