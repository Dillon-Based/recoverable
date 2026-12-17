"""Deadline polling and fixed-rate pacing, for tests that wait on a running system."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator


def _pause(seconds: float) -> None:
    threading.Event().wait(seconds)


def wait_until[T](
    check: Callable[[], T],
    *,
    timeout_s: float,
    interval_s: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = _pause,
) -> T:
    """Call `check` until it returns something truthy or `timeout_s` passes; return its last result."""
    deadline = clock() + timeout_s
    while not (result := check()) and clock() < deadline:
        pause(interval_s)
    return result


def ticks(
    duration_s: float,
    interval_s: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = _pause,
) -> Iterator[float]:
    """Yield the seconds elapsed, every `interval_s`, until `duration_s` has passed."""
    started = due = clock()
    while (elapsed := clock() - started) < duration_s:
        yield elapsed
        # A slow iteration does not earn a burst afterwards.
        due = max(due + interval_s, clock())
        pause(due - clock())
