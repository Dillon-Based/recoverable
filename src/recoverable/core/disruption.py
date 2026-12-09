"""Disruption Duration (glossary, AD-7): pure, over a Probe timeline."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

SUCCESSES_TO_RECOVER = 3
ABORT_CEILING_S = 600.0  # AD-7


def abort_deadline_s(tolerances: Sequence[float]) -> float:
    """Seconds after which an unrecovered Experiment is aborted: 2 x strictest tolerance, at most 600."""
    if not tolerances:
        raise ValueError("abort_deadline_s: no Impact Tolerances")
    return min(2 * min(tolerances), ABORT_CEILING_S)


def disruption_duration(
    timeline: Sequence[Mapping[str, object]], ended_at_s: float
) -> tuple[float, bool]:
    """Seconds from the first failed Probe to the first of three consecutive successes.

    Returns `(seconds, recovered)`. Zero and recovered if no Probe fails. If the
    timeline ends before three consecutive successes, `recovered` is False and the
    seconds are a lower bound: `ended_at_s` minus the first failure. An empty
    timeline raises ValueError.
    """
    if not timeline:
        raise ValueError("disruption_duration: empty timeline")
    first_failure: float | None = None
    run_start: float | None = None
    run_length = 0
    for sample in timeline:
        offset = float(sample["offset_s"])  # type: ignore[arg-type]
        if sample["ok"]:
            if first_failure is None:
                continue
            if run_length == 0:
                run_start = offset
            run_length += 1
            if run_length >= SUCCESSES_TO_RECOVER:
                assert run_start is not None
                return run_start - first_failure, True
        else:
            if first_failure is None:
                first_failure = offset
            run_length = 0
            run_start = None
    if first_failure is None:
        return 0.0, True
    return max(ended_at_s - first_failure, 0.0), False
