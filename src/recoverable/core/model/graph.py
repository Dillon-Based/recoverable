"""The `graph.json` document (AD-2) and the snapshot `core.graph.build()` turns into it."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from recoverable.core.model.types import KebabId, UtcDatetime, VersionOne

Basis = Literal["state", "plan"]
_NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Component(_Frozen):
    id: KebabId
    third_party: bool
    entry_point: bool


class Edge(_Frozen):
    """A Dependency between two Components, caller to callee."""

    source: KebabId = Field(alias="from")
    target: KebabId = Field(alias="to")
    kind: Literal["declared", "observed", "both"]
    hidden_coupling: bool


class Dependency(_Frozen):
    business_service: KebabId
    component: KebabId
    critical: bool
    noncritical_reason: _NonEmptyStr | None  # never omitted


class UnmanagedResource(_Frozen):
    id: _NonEmptyStr
    type: _NonEmptyStr


class Graph(_Frozen):
    schema_version: VersionOne
    basis: Basis
    as_of: UtcDatetime
    components: tuple[Component, ...]
    edges: tuple[Edge, ...]
    dependencies: tuple[Dependency, ...]
    unmanaged_resources: tuple[UnmanagedResource, ...]


class DeclaredEdge(_Frozen):
    source: KebabId
    target: KebabId


class BusinessService(_Frozen):
    """What the catalog says about one Business Service, as `core.graph.build()` needs it."""

    id: KebabId
    entry_point: KebabId
    does_not_call: frozenset[KebabId]
    noncritical_reasons: dict[KebabId, _NonEmptyStr]


class Snapshot(_Frozen):
    """What an adapter read from one input, in any order and possibly repeated."""

    components: tuple[Component, ...]
    declared_edges: tuple[DeclaredEdge, ...]
