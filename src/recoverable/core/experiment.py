"""Run one Experiment over injected ports and hand the Experiment Record to a sink.

Pure: time, faults, Probes and tag reads arrive through the Protocols below.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from recoverable.core import evidence
from recoverable.core.disruption import ABORT_CEILING_S, abort_deadline_s, disruption_duration
from recoverable.core.graph import blast_radius
from recoverable.core.guardrail import guardrail_decision
from recoverable.core.model.graph import Graph

if TYPE_CHECKING:
    from recoverable.core.model.control_map import ControlMap
    from recoverable.core.model.record import ExperimentRecord

BASELINE_SUCCESSES = 30
BASELINE_LIMIT_S = 120

logger = logging.getLogger(__name__)


class ExperimentRefused(Exception):
    """The guardrail refused the request; no fault was injected and nothing was recorded."""


class BaselineNotReached(Exception):
    """The Probes never reached the consecutive successes needed to start the fault."""


@dataclass(frozen=True)
class ExperimentSpec:
    name: str
    target_component: str
    fault_type: str
    mechanism: str
    adapter: str
    fault_duration_s: float
    resources: tuple[str, ...]


@dataclass(frozen=True)
class ProbeSample:
    ok: bool
    status: int | None


class FaultInjector(Protocol):
    def start(self, component: str, fault: ExperimentSpec) -> object:
        """Start `fault` against `component` and return the handle `stop` takes."""
        ...

    def stop(self, handle: object) -> None:
        """End the fault; the runner calls it once."""
        ...


class ProbeSource(Protocol):
    def probe(self, business_service: str) -> ProbeSample: ...


class TagReader(Protocol):
    def read_tags(self, resource: str) -> Mapping[str, str]: ...


class Clock(Protocol):
    def now(self) -> datetime:
        """The current aware UTC time."""
        ...

    def sleep(self, seconds: float) -> None: ...


_FIELDS = {"fault_type", "mechanism", "adapter", "fault_duration_s", "resources", "component"}


def parse_experiments(data: object) -> dict[str, ExperimentSpec]:
    """Parse `experiments.yaml` (name -> entry); raise ValueError naming the bad field."""
    if not isinstance(data, dict) or not data:
        raise ValueError("experiments: must be a non-empty mapping")
    specs: dict[str, ExperimentSpec] = {}
    for name, entry in data.items():
        path = f"experiments.{name}"
        if not isinstance(name, str) or not name:
            raise ValueError(f"{path}: name must be a non-empty string")
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: must be a mapping")
        for key in entry:
            if key not in _FIELDS:
                raise ValueError(f"{path}.{key}: unknown field")
        for key in ("fault_type", "mechanism", "adapter"):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{path}.{key}: must be a non-empty string")
        component = entry.get("component", name)
        if not isinstance(component, str) or not component.strip():
            raise ValueError(f"{path}.component: must be a non-empty string")
        duration = entry.get("fault_duration_s")
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int | float)
            or not 0 < duration < float("inf")
        ):
            raise ValueError(f"{path}.fault_duration_s: must be a finite positive number")
        if duration > ABORT_CEILING_S:
            raise ValueError(f"{path}.fault_duration_s: must not exceed {ABORT_CEILING_S}")
        resources = entry.get("resources")
        if (
            not isinstance(resources, list)
            or not resources
            or any(not isinstance(r, str) or not r.strip() for r in resources)
        ):
            raise ValueError(f"{path}.resources: must be a non-empty list of strings")
        specs[name] = ExperimentSpec(
            name=name,
            target_component=component,
            fault_type=entry["fault_type"],
            mechanism=entry["mechanism"],
            adapter=entry["adapter"],
            fault_duration_s=float(duration),
            resources=tuple(resources),
        )
    return specs


def run_experiment(
    spec: ExperimentSpec,
    graph_json: bytes,
    tolerances: Mapping[str, float],
    injector: FaultInjector,
    probes: ProbeSource,
    tags: TagReader,
    clock: Clock,
    control_map: ControlMap,
    *,
    run_id: str,
    record_id: str,
    sink: Callable[[ExperimentRecord], object],
    requested_components: Sequence[str] | None = None,
) -> ExperimentRecord:
    """Baseline, inject, probe each Business Service every second, record, hand to `sink`."""
    graph = Graph.model_validate_json(graph_json)
    target = spec.target_component
    if target not in {c.id for c in graph.components}:
        raise ValueError(f"target_component: {target!r} is not in the graph")
    services = blast_radius(graph, target)
    if not services:
        raise ValueError(f"target_component: no Business Service depends on {target!r}")

    if missing := [s for s in services if s not in tolerances]:
        raise ValueError(f"tolerances: no Impact Tolerance for {', '.join(missing)}")

    requested = [target] if requested_components is None else list(requested_components)
    tags_by_resource = {target: tags.read_tags(target)}
    for resource in spec.resources:
        tags_by_resource[resource] = tags.read_tags(resource)
    decision = guardrail_decision(requested, target, tags_by_resource)
    if not decision.allowed:
        logger.error(
            "experiment refused run_id=%s target=%s reasons=%s",
            run_id, target, "; ".join(decision.reasons),
        )
        raise ExperimentRefused(
            f"run {run_id}: refused {target!r}: {'; '.join(decision.reasons)}"
        )

    deadline_s = abort_deadline_s([tolerances[s] for s in services])
    _await_baseline(services, probes, clock)

    timelines: dict[str, list[dict[str, object]]] = {s: [] for s in services}
    handle = injector.start(target, spec)
    started_at = clock.now()  # offset 0: the fault is in place
    stopped = False

    def stop_fault() -> None:
        nonlocal stopped
        if not stopped:
            stopped = True
            injector.stop(handle)

    try:
        aborted = _probe_until_recovered(
            spec, services, probes, clock, started_at, timelines, stop_fault, deadline_s
        )
    finally:
        stop_fault()
    ended_at = clock.now()
    ended_at_s = (ended_at - started_at).total_seconds()

    results = []
    for service in services:
        duration, recovered = disruption_duration(timelines[service], ended_at_s)
        tolerance = tolerances[service]
        results.append(
            {
                "business_service": service,
                "component": target,
                "disruption_duration_s": duration,
                "impact_tolerance_s": tolerance,
                "aborted": not recovered,
                "passed": recovered and duration <= tolerance,
            }
        )
    record = evidence.build_experiment_record(
        graph_json,
        target_component=target,
        fault_type=spec.fault_type,
        mechanism=spec.mechanism,
        started_at=started_at,
        ended_at=ended_at,
        aborted=aborted,
        results=results,
        probe_timelines=timelines,
        record_id=record_id,
        run_id=run_id,
        as_of=ended_at,
        control_map=control_map,
    )
    sink(record)
    return record


def _await_baseline(services: tuple[str, ...], probes: ProbeSource, clock: Clock) -> None:
    streaks = dict.fromkeys(services, 0)
    for tick in range(BASELINE_LIMIT_S):
        if tick:
            clock.sleep(1)
        for service in services:
            streaks[service] = streaks[service] + 1 if probes.probe(service).ok else 0
        if all(streak >= BASELINE_SUCCESSES for streak in streaks.values()):
            return
    raise BaselineNotReached(
        f"Probes did not reach {BASELINE_SUCCESSES} consecutive successes "
        f"within {BASELINE_LIMIT_S} s: {streaks}"
    )


def _probe_until_recovered(
    spec: ExperimentSpec,
    services: tuple[str, ...],
    probes: ProbeSource,
    clock: Clock,
    t0: datetime,
    timelines: dict[str, list[dict[str, object]]],
    stop_fault: Callable[[], None],
    deadline_s: float,
) -> bool:
    """Fill `timelines`; return True if the abort deadline ended the run unrecovered.

    The fault ends at the first Probe at or past its duration, so a switch that holds
    the outage until it is stopped can recover; probing goes on until every Result has.
    """
    tick = 0
    while True:
        offset = (clock.now() - t0).total_seconds()
        for service in services:
            sample = probes.probe(service)
            timelines[service].append({"offset_s": offset, "ok": sample.ok, "status": sample.status})
        if offset >= spec.fault_duration_s:
            stop_fault()
        if offset >= spec.fault_duration_s and all(
            disruption_duration(timelines[s], offset)[1] for s in services
        ):
            return False
        if offset >= deadline_s:
            stop_fault()
            return True
        tick += 1
        clock.sleep(max(tick - (clock.now() - t0).total_seconds(), 0.0))
