"""Disruption Duration (glossary, AD-7): pure, over a Probe timeline."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

SUCCESSES_TO_RECOVER = 3
ABORT_CEILING_S = 600.0  # AD-7
PROBE_INTERVAL_S = 1.0  # an Experiment probes every Business Service once a second (`core.experiment`)


def abort_deadline_s(tolerances: Sequence[float]) -> float:
    """Seconds after which an unrecovered Experiment is aborted: 2 x strictest tolerance, at most 600."""
    if not tolerances:
        raise ValueError("abort_deadline_s: no Impact Tolerances")
    return min(2 * min(tolerances), ABORT_CEILING_S)


def disruption_duration(timeline: Sequence[Mapping[str, object]], ended_at_s: float) -> tuple[float, bool]:
    """Seconds of the longest outage: first failed Probe to the first of three consecutive successes.

    An outage ends at three consecutive successes; a later failure starts a new one, so a
    stray failure before the fault lands cannot hide the real outage. Returns
    `(seconds, recovered)`. Zero and recovered if no Probe fails. If the timeline ends
    inside an outage, `recovered` is False and that outage lasts `ended_at_s` minus its
    first failure. An empty timeline raises ValueError.
    """
    if not timeline:
        raise ValueError("disruption_duration: empty timeline")
    longest = 0.0
    outage_start: float | None = None
    run_start: float | None = None
    run_length = 0
    for sample in timeline:
        offset = float(sample["offset_s"])  # ty: ignore[invalid-argument-type]
        if sample["ok"]:
            if outage_start is None:
                continue
            if run_length == 0:
                run_start = offset
            run_length += 1
            if run_length >= SUCCESSES_TO_RECOVER:
                assert run_start is not None  # noqa: S101 - narrows the type; a run that recovered has a start
                longest = max(longest, run_start - outage_start)
                outage_start = None
                run_start = None
                run_length = 0
        else:
            if outage_start is None:
                outage_start = offset
            run_length = 0
            run_start = None
    if outage_start is None:
        return longest, True
    return max(longest, ended_at_s - outage_start, 0.0), False
