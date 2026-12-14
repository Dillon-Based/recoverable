"""The Catalog (`services.yaml`): its Business Services and Components, as `core.catalog.parse_catalog` builds them.

A `Catalog` may be incomplete: a Business Service in it can lack a Probe or an Impact Tolerance, which only
the Resilience Check accepts. A `CompleteCatalog` has both for every Business Service.
"""

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from recoverable.core.model.graph import Graph
from recoverable.core.model.types import KebabId

# int or float as written, so 50 stays 50 in a Runbook and in the policy input.
Number = int | float


class MissingDependencies(ValueError):
    """The Catalog names a Business Service the graph has no Dependencies for."""


class _Frozen(BaseModel):
    # Not strict: `parse_catalog` builds these only from data `validate_catalog` already accepted.
    model_config = ConfigDict(frozen=True, extra="forbid")


class Probe(_Frozen):
    method: Literal["GET", "POST"]
    path: str
    timeout_s: Number
    expect_status: tuple[int, ...]


class ImpactTolerance(_Frozen):
    seconds: Number
    label: str


class DependencyEntry(_Frozen):
    """What the Catalog says about one Dependency: critical unless marked otherwise with a reason (ADR 0001)."""

    critical: bool = True
    noncritical_reason: str | None = None


class BusinessService(_Frozen):
    """One Business Service as the Catalog declares it; in an incomplete Catalog it may lack a Probe or Impact Tolerance."""

    id: KebabId
    name: str
    entry_point: KebabId
    probe: Probe | None = None
    impact_tolerance: ImpactTolerance | None = None
    dependencies: Mapping[KebabId, DependencyEntry] = {}
    does_not_call: Mapping[KebabId, str] = {}  # Component id to the reason it is not called

    @property
    def noncritical_reasons(self) -> dict[str, str]:
        """Each Component the Catalog marks non-critical, with its reason."""
        return {
            component: entry.noncritical_reason
            for component, entry in self.dependencies.items()
            if not entry.critical and entry.noncritical_reason
        }


class CompleteBusinessService(BusinessService):
    """A Business Service with both its Probe and its Impact Tolerance."""

    probe: Probe
    impact_tolerance: ImpactTolerance


class Catalog(_Frozen):
    """The Business Services, iterated in id order, and the Components they may name."""

    components: tuple[KebabId, ...]
    services: Mapping[KebabId, BusinessService]

    def require_dependencies(self, graph: Graph) -> None:
        """Raise MissingDependencies for the first Business Service, by id, with no Dependencies in `graph`."""
        with_dependencies = {d.business_service for d in graph.dependencies}
        for service_id in self.services:
            if service_id not in with_dependencies:
                raise MissingDependencies(
                    f"Business Service {service_id!r} has no Dependencies in the graph; it predates the catalog"
                )

    def policy_view(self) -> dict[str, Any]:
        """The Catalog as `services.yaml` wrote it, as JSON values: an absent field stays absent for the Policies."""
        return {
            "components": list(self.components),
            "services": {
                service_id: service.model_dump(mode="json", exclude_unset=True, exclude={"id"})
                for service_id, service in self.services.items()
            },
        }


class CompleteCatalog(Catalog):
    """A Catalog in which every Business Service is complete."""

    services: Mapping[KebabId, CompleteBusinessService]
