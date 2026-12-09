"""The `graph.json` (AD-2) and `observed.json` documents, and the inputs `core.graph` turns into them."""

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


class UnmappedPeer(_Frozen):
    """A traced call where at least one end is not a Component."""

    source: _NonEmptyStr = Field(alias="from")
    peer: _NonEmptyStr


class Graph(_Frozen):
    schema_version: VersionOne
    basis: Basis
    as_of: UtcDatetime
    components: tuple[Component, ...]
    edges: tuple[Edge, ...]
    dependencies: tuple[Dependency, ...]
    unmanaged_resources: tuple[UnmanagedResource, ...]
    unmapped_peers: tuple[UnmappedPeer, ...]


class ObservedEdge(_Frozen):
    source: KebabId = Field(alias="from")
    target: KebabId = Field(alias="to")


class Observed(_Frozen):
    """`observed.json`: what the traces showed, in Component ids, so it outlives the estate."""

    schema_version: VersionOne
    as_of: UtcDatetime
    edges: tuple[ObservedEdge, ...]
    unmapped_peers: tuple[UnmappedPeer, ...]


class Span(_Frozen):
    """The parts of one traced span that can show a Dependency."""

    trace_id: _NonEmptyStr
    span_id: _NonEmptyStr
    parent_span_id: _NonEmptyStr | None
    kind: Literal["client", "server", "other"]
    service: _NonEmptyStr  # the resource's `service.name`
    peer: _NonEmptyStr | None  # `server.address`, else `net.peer.name`
    start: UtcDatetime


class PeerComponent(_Frozen):
    """A network address that belongs to a Component (AD-4)."""

    address: _NonEmptyStr
    component: KebabId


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
    peers: tuple[PeerComponent, ...] | None = None  # None: the input does not say
    # State only: the ARNs of managed resources, and the ids AWS made for them (a VPC's default security group).
    managed_arns: frozenset[str] = frozenset()
    managed_ids: frozenset[str] = frozenset()
