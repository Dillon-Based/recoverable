"""Suggest the Impact Tolerance from the ledger. Read-only; edits nothing.

    uv run python scripts/calibrate_tolerances.py

The rule (story 5.6): the tolerance is 1.5 x the slowest recovery among the
Experiments meant to pass, and must keep  tolerance < redis fault duration
< 2 x tolerance, so the redis run fails without reaching its abort deadline. If
the redis fault duration falls outside that window, shorten the redis template
(`infra/estate/fis_experiments.tf` and `fault_duration_s` in `experiments.yaml`).

The latest record that did not abort is used for each Component. Exit 0 prints a
suggestion; exit 1 means a Component meant to pass has no usable record yet.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MEANT_TO_PASS = ("api", "payments-svc", "ledger-svc", "postgres", "card-network")
FAILING = "redis"
FACTOR = 1.5
STEP_S = 10  # tolerances are rounded up to a whole ten seconds
# FIS accepts a network-blackhole `duration` of 1 to 720 minutes, so the redis fault is at
# least 60 s. The service then recovers about RECOVERY_LAG_S after the fault ends (measured
# 23 s in story 5.5), and that must land before the abort deadline, 2 x tolerance.
MIN_REDIS_FAULT_S = 60
RECOVERY_LAG_S = 25


def slowest_recovery(latest: Mapping[str, float]) -> float:
    """The longest Disruption Duration across the Components meant to pass."""
    return max(latest[component] for component in MEANT_TO_PASS)


def tolerance_floor() -> float:
    """The smallest tolerance whose abort deadline clears the shortest possible redis run."""
    return math.ceil((MIN_REDIS_FAULT_S + RECOVERY_LAG_S) / 2 / STEP_S) * STEP_S


def suggested_tolerance(slowest_s: float) -> float:
    return max(math.ceil(FACTOR * slowest_s / STEP_S) * STEP_S, tolerance_floor())


def redis_window_holds(tolerance_s: float, redis_fault_s: float) -> bool:
    return tolerance_s < redis_fault_s < 2 * tolerance_s


def redis_fault_for(tolerance_s: float) -> float:
    """A redis fault just past the tolerance: the service recovers some seconds after the
    fault ends, and that lag must still land before the abort deadline (2 x tolerance)."""
    return max(MIN_REDIS_FAULT_S, math.ceil(1.1 * tolerance_s))


def latest_recoveries(records: Iterable[tuple[str, str, bool, float]]) -> dict[str, float]:
    """Latest non-aborted recovery per Component.

    Each row is (target component, started_at, aborted, longest Disruption Duration
    among its Results); `started_at` is any sortable timestamp string.
    """
    latest: dict[str, tuple[str, float]] = {}
    for target, started_at, aborted, longest in records:
        if aborted:
            continue
        if target not in latest or started_at > latest[target][0]:
            latest[target] = (started_at, longest)
    return {target: longest for target, (_, longest) in latest.items()}


def report(latest: Mapping[str, float], redis_fault_s: float) -> tuple[int, str]:
    missing = [c for c in MEANT_TO_PASS if c not in latest]
    if missing:
        return 1, f"no non-aborted record yet for: {', '.join(missing)}"
    slowest = slowest_recovery(latest)
    tolerance = suggested_tolerance(slowest)
    lines = [f"{c}: {latest[c]:.1f} s" for c in MEANT_TO_PASS]
    lines.append(f"slowest recovery among those meant to pass: {slowest:.1f} s")
    lines.append(f"suggested Impact Tolerance (1.5 x, up to 10 s, at least the redis floor): {tolerance:g} s")
    if redis_window_holds(tolerance, redis_fault_s):
        lines.append(f"redis fault {redis_fault_s:g} s: inside ({tolerance:g}, {2 * tolerance:g}); keep it")
    else:
        lines.append(
            f"redis fault {redis_fault_s:g} s is outside ({tolerance:g}, {2 * tolerance:g}): "
            f"set it to {redis_fault_for(tolerance):g} s"
        )
    return 0, "\n".join(lines)


def main() -> int:
    from recoverable.adapters.ledger_store import load_records
    from recoverable.core.model.record import ExperimentRecord

    rows = [
        (
            r.body.target_component,
            r.body.started_at.isoformat(),
            r.body.aborted,
            max(result.disruption_duration_s for result in r.body.results),
        )
        for r in load_records(ROOT / "evidence" / "ledger")
        if isinstance(r, ExperimentRecord)
    ]
    experiments = yaml.safe_load((ROOT / "experiments.yaml").read_text())
    code, text = report(latest_recoveries(rows), float(experiments["redis"]["fault_duration_s"]))
    print(text, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
