"""The real `ProbeSource`: the catalog Probe of each Business Service against the API origin."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from recoverable.adapters.probes.http import catalog_probe_once
from recoverable.core.experiment import ProbeSample


class CatalogProbeSource:
    def __init__(
        self,
        base_url: str,
        catalog: Mapping[str, Any],
        probe: Callable[[str, Mapping[str, Any]], tuple[bool, int | None]] = catalog_probe_once,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._services = catalog["services"]
        self._probe = probe

    def probe(self, business_service: str) -> ProbeSample:
        spec = self._services[business_service]["probe"]
        ok, status = self._probe(self._base_url + spec["path"], spec)
        return ProbeSample(ok=bool(ok), status=status)
