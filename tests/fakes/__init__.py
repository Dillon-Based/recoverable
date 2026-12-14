"""Test doubles for the ports: the Experiment ports (B-2) — fake clock, fake fault injector,
scripted Probes and fake tag reader — and the Resilience Check's PolicyEvaluator.
None touches AWS, real time or Conftest."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from recoverable.core.experiment import ExperimentSpec, ProbeSample
from recoverable.core.policy_input import PolicyFinding, PolicyResults, TierResult


class FakeClock:
    """Aware UTC time that moves only when `sleep` is called."""

    def __init__(self, start: datetime = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


class FakeFaultInjector:
    """Records `("start", (component, fault))` and `("stop", handle)` calls, and when each happened."""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self.calls: list[tuple[str, object]] = []
        self.times: list[datetime] = []
        self._clock = clock

    def start(self, component: str, fault: ExperimentSpec) -> object:
        self._record("start", (component, fault))
        return f"handle-{component}"

    def stop(self, handle: object) -> None:
        self._record("stop", handle)

    def _record(self, name: str, argument: object) -> None:
        self.calls.append((name, argument))
        if self._clock is not None:
            self.times.append(self._clock.now())

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class ScriptedProbeSource:
    """Per Business Service, a script of S/F characters consumed one per call.

    The last character repeats once the script is used up. `raise_at` maps a
    service to the 0-based call index at which `probe` raises RuntimeError. With a
    `clock`, each call takes `latency_s` of its time, as a slow real Probe would.
    """

    def __init__(
        self,
        scripts: Mapping[str, str],
        raise_at: Mapping[str, int] | None = None,
        *,
        clock: FakeClock | None = None,
        latency_s: float = 0.0,
    ) -> None:
        self._clock = clock
        self._latency_s = latency_s
        self._scripts = dict(scripts)
        self._raise_at = dict(raise_at or {})
        self.calls = dict.fromkeys(self._scripts, 0)

    def probe(self, business_service: str) -> ProbeSample:
        if self._clock is not None:
            self._clock.sleep(self._latency_s)
        index = self.calls[business_service]
        self.calls[business_service] += 1
        if self._raise_at.get(business_service) == index:
            raise RuntimeError("probe source failed")
        script = self._scripts[business_service]
        ok = script[min(index, len(script) - 1)] == "S"
        return ProbeSample(ok=ok, status=200 if ok else None)


class FakeTagReader:
    """Returns `tags` for any resource, or `by_resource[resource]` where given; records reads."""

    def __init__(
        self,
        tags: Mapping[str, str] | None = None,
        by_resource: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        self._tags = dict(tags or {})
        self._by_resource = {k: dict(v) for k, v in (by_resource or {}).items()}
        self.reads: list[str] = []

    def read_tags(self, resource: str) -> Mapping[str, str]:
        self.reads.append(resource)
        return self._by_resource.get(resource, self._tags)


class FakePolicyEvaluator:
    """Gives the same `findings` and `tiers` for every policy input, records each input, or raises `error` when given one.

    `tiers` None gives one tier result, `low` with no signals, when the input has tier data and none otherwise,
    as the shipped Policies do.
    """

    def __init__(
        self, *findings: PolicyFinding, tiers: tuple[TierResult, ...] | None = None, error: Exception | None = None
    ) -> None:
        self._findings = findings
        self._tiers = tiers
        self._error = error
        self.inputs: list[dict] = []

    def __call__(self, policy_input: dict, /) -> PolicyResults:
        self.inputs.append(policy_input)
        if self._error is not None:
            raise self._error
        if self._tiers is not None:
            return PolicyResults(self._findings, self._tiers)
        default = () if policy_input["change_risk_tier"] is None else (TierResult("1.0.0", "low", ()),)
        return PolicyResults(self._findings, default)
