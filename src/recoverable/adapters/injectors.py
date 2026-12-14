"""`FaultInjector` mechanisms: the stub switch and FIS. Each rolls the fault back on failure."""

from __future__ import annotations

import contextlib
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from recoverable.adapters.estate import EXPERIMENT_TAG, EstateError, find_template
from recoverable.core.experiment import ExperimentSpec
from recoverable.core.guardrail import DEMO_TAG, DEMO_TAG_VALUE

STOP_ATTEMPTS = 3
_FIS_RUNNING = {"pending", "initiating", "running"}


def _retry(action: Callable[[], None], sleep: Callable[[float], None]) -> None:
    for attempt in range(STOP_ATTEMPTS):
        try:
            action()
            return
        except Exception:
            if attempt == STOP_ATTEMPTS - 1:
                raise
            sleep(1.0)


class StubSwitchInjector:
    """Writes `fail` to the one SSM parameter of the entry and `ok` back on stop."""

    def __init__(self, ssm: Any, sleep: Callable[[float], None] = time.sleep) -> None:
        self._ssm = ssm
        self._sleep = sleep

    def _put(self, name: str, value: str) -> None:
        self._ssm.put_parameter(Name=name, Value=value, Type="String", Overwrite=True)

    def start(self, component: str, fault: ExperimentSpec) -> object:
        names = [r for r in fault.resources if r.startswith("/")]
        if len(names) != 1:
            raise EstateError(f"{fault.name}: expected one SSM parameter resource, found {len(names)}")
        name = names[0]
        try:
            self._put(name, "fail")
        except BaseException:
            # Best effort to turn the switch back; the failure to report is the one being raised.
            with contextlib.suppress(Exception):
                _retry(lambda: self._put(name, "ok"), self._sleep)
            raise
        return name

    def stop(self, handle: object) -> None:
        _retry(lambda: self._put(str(handle), "ok"), self._sleep)


class FisInjector:
    """Starts the FIS experiment of the entry's template; stops it only while it is running."""

    def __init__(self, fis: Any, sleep: Callable[[float], None] = time.sleep) -> None:
        self._fis = fis
        self._sleep = sleep

    def start(self, component: str, fault: ExperimentSpec) -> object:
        template = find_template(self._fis, fault.name)
        response = self._fis.start_experiment(
            clientToken=str(uuid.uuid4()),
            experimentTemplateId=template,
            tags={DEMO_TAG: DEMO_TAG_VALUE, EXPERIMENT_TAG: fault.name},
        )
        return response["experiment"]["id"]

    def stop(self, handle: object) -> None:
        def attempt() -> None:
            status = self._fis.get_experiment(id=handle)["experiment"]["state"]["status"]
            if status in _FIS_RUNNING:
                self._fis.stop_experiment(id=handle)

        _retry(attempt, self._sleep)


def injector_for(spec: ExperimentSpec, clients: Mapping[str, Any], sleep: Callable[[float], None] = time.sleep):
    """The injector of `spec.adapter`; `clients` holds `ssm` and `fis`."""
    if spec.adapter == "stub_switch":
        return StubSwitchInjector(clients["ssm"], sleep)
    if spec.adapter == "fis":
        return FisInjector(clients["fis"], sleep)
    raise ValueError(f"{spec.name}: unknown adapter {spec.adapter!r}")
