"""Read `terraform show -json` plan output into a graph snapshot (AD-14)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from recoverable.core.model.graph import Component, DeclaredEdge, PeerComponent, Snapshot
from recoverable.core.model.types import KebabId

_COMPONENT_TAG = "recoverable:component"
_THIRD_PARTY_TAG = "recoverable:third-party"
_ENTRY_POINT_TAG = "recoverable:entry-point"
_PLATFORM = "_platform"
# Only these name a Dependency: security-group rules, for one, point from callee to caller.
_CALLER_TYPES = {"aws_ecs_task_definition", "aws_ecs_service"}
# `aws_x.name` at the start of `aws_x.name[0].attr`.
_RESOURCE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_COMPONENT_ID = TypeAdapter(KebabId)
PEER_OUTPUT = "data_peer_components"
_PEERS = TypeAdapter(list[PeerComponent])


class TerraformPlanError(ValueError):
    """The input is not a plan this adapter can read in full."""


class _Resource(BaseModel):
    mode: str
    type: str
    name: str


class _PlannedResource(_Resource):
    values: dict[str, Any] = {}


class _ConfiguredResource(_Resource):
    expressions: dict[str, Any] = {}


class _PlannedModule(BaseModel):
    resources: list[_PlannedResource] = []
    child_modules: list[Any] = []


class _ConfiguredModule(BaseModel):
    resources: list[_ConfiguredResource] = []
    module_calls: dict[str, Any] = {}


class _PlannedValues(BaseModel):
    root_module: _PlannedModule
    outputs: dict[str, dict[str, Any]] = {}


class _Configuration(BaseModel):
    root_module: _ConfiguredModule


class _Plan(BaseModel):
    planned_values: _PlannedValues
    configuration: _Configuration
    complete: bool = True  # false for a targeted plan, whose planned_values are only a part
    errored: bool = False


def read_plan(path: Path) -> Snapshot:
    """Components, Declared Dependencies and peer addresses of the plan JSON at `path`.

    Raises OSError if the file cannot be read and TerraformPlanError if it cannot be used.
    """
    try:
        document = json.loads(path.read_bytes())
    except (ValueError, RecursionError) as exc:
        raise TerraformPlanError(f"not JSON: {exc}") from None
    try:
        plan = _Plan.model_validate(document)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or 'document'}: {error['msg']}" for error in exc.errors()
        )
        raise TerraformPlanError(f"not `terraform show -json` plan output: {problems}") from None
    if plan.errored:
        raise TerraformPlanError("is from a plan that errored, so it may be partial")
    if not plan.complete:
        raise TerraformPlanError("is an incomplete plan, such as a targeted one")
    planned, configured = plan.planned_values.root_module, plan.configuration.root_module
    if configured.module_calls or planned.child_modules:
        raise TerraformPlanError("has child modules, which Discovery does not read")

    flags: dict[str, set[str]] = {}  # Component id to the flag tags set on any of its resources
    owners: dict[str, set[str]] = {}  # `type.name` to Component ids, over all its instances
    for resource in planned.resources:
        if resource.mode != "managed":
            continue
        address = f"{resource.type}.{resource.name}"
        tags = _tags(resource.values)
        component = tags.get(_COMPONENT_TAG)
        if component is None or component == _PLATFORM:
            continue
        try:
            _COMPONENT_ID.validate_python(component, strict=True)
        except ValidationError:
            raise TerraformPlanError(
                f"{address}: {_COMPONENT_TAG} tag {component!r} is not a kebab-case Component id"
            ) from None
        owners.setdefault(address, set()).add(component)
        flags.setdefault(component, set()).update(
            tag for tag in (_THIRD_PARTY_TAG, _ENTRY_POINT_TAG) if tags.get(tag) == "true"
        )

    edges: list[DeclaredEdge] = []
    for resource in configured.resources:
        if resource.mode != "managed" or resource.type not in _CALLER_TYPES:
            continue
        callers = owners.get(f"{resource.type}.{resource.name}", set())
        for reference in _references(resource.expressions):
            match = _RESOURCE.match(reference)
            callees = owners.get(match.group(), set()) if match else set()
            edges.extend(DeclaredEdge(source=a, target=b) for a in callers for b in callees)

    return Snapshot(
        components=tuple(
            Component(id=component, third_party=_THIRD_PARTY_TAG in set_tags, entry_point=_ENTRY_POINT_TAG in set_tags)
            for component, set_tags in flags.items()
        ),
        declared_edges=tuple(edges),
        peers=_peers(plan.planned_values.outputs),
    )


def _peers(outputs: dict[str, dict[str, Any]]) -> tuple[PeerComponent, ...] | None:
    """The peer table, or None when the plan lacks it: Terraform omits an unknown output's value."""
    value = outputs.get(PEER_OUTPUT, {}).get("value")
    if value is None:
        return None
    try:
        return tuple(_PEERS.validate_python(value))
    except ValidationError:
        raise TerraformPlanError(f"output {PEER_OUTPUT} is not a list of {{address, component}}") from None


def _tags(values: dict[str, Any]) -> dict[str, Any]:
    """The resource's own tags over the ones it inherits from the provider."""
    tags: dict[str, Any] = {}
    for key in ("tags_all", "tags"):
        if isinstance(values.get(key), dict):
            tags.update(values[key])
    return tags


def _references(node: object) -> Iterator[str]:
    """Every reference in an expressions tree, nested blocks included."""
    if isinstance(node, dict):
        for key, child in node.items():
            if key == "references" and isinstance(child, list):
                yield from (item for item in child if isinstance(item, str))
            elif key != "constant_value":  # a literal, whatever keys it holds
                yield from _references(child)
    elif isinstance(node, list):
        for child in node:
            yield from _references(child)
