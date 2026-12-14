"""Read `terraform show -json` plan and state output into a graph snapshot (AD-14)."""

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
_CHILD_MODULES = "has child modules, which Discovery does not read"


class TerraformPlanError(ValueError):
    """The input is not a plan this adapter can read in full."""


class TerraformStateError(ValueError):
    """The input is not the state of a deployed estate."""


class _Resource(BaseModel):
    mode: str
    type: str
    name: str


class _PlannedResource(_Resource):
    address: str = ""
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


class _StateValues(BaseModel):
    root_module: _PlannedModule = _PlannedModule()  # state lists resources in the same shape
    outputs: dict[str, dict[str, Any]] = {}


class _State(BaseModel):
    format_version: str
    values: _StateValues = _StateValues()  # absent once everything is destroyed


def read_plan(path: Path) -> Snapshot:
    """Components, Declared Dependencies and peer addresses of the plan JSON at `path`.

    Raises OSError if the file cannot be read and TerraformPlanError if it cannot be used.
    """
    return _plan_snapshot(_plan(path))


def planned_resources(path: Path) -> list[dict[str, Any]]:
    """Address, type and `tags_all` of each planned managed resource whose planned values have a `tags_all` key.

    A resource without that key cannot carry tags, so it is left out. Raises OSError and TerraformPlanError as `read_plan` does.
    """
    return _taggable(_plan(path))


def planned_values(path: Path) -> dict[str, dict[str, Any]]:
    """Each planned managed resource by address: its `type`, `component` and planned `values`.

    `component` is the `recoverable:component` tag, or None for `_platform` and untagged resources.
    Raises OSError and TerraformPlanError as `read_plan` does.
    """
    return _planned_values(_plan(path))


def read_plan_with_resources(path: Path) -> tuple[Snapshot, list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """`read_plan`, `planned_resources` and `planned_values` of the plan at `path`, from one read; raises as `read_plan` does."""
    plan = _plan(path)
    return _plan_snapshot(plan), _taggable(plan), _planned_values(plan)


def _planned_values(plan: _Plan) -> dict[str, dict[str, Any]]:
    if plan.planned_values.root_module.child_modules:
        raise TerraformPlanError(_CHILD_MODULES)
    values: dict[str, dict[str, Any]] = {}
    for r in plan.planned_values.root_module.resources:
        if r.mode != "managed":
            continue
        component = _tags(r.values).get(_COMPONENT_TAG)
        values[r.address or f"{r.type}.{r.name}"] = {
            "type": r.type,
            "component": None if component == _PLATFORM or not isinstance(component, str) else component,
            "values": r.values,
        }
    return values


def _plan_snapshot(plan: _Plan) -> Snapshot:
    planned = plan.planned_values.root_module
    if planned.child_modules:
        raise TerraformPlanError(_CHILD_MODULES)
    flags, owners = _components(planned.resources, TerraformPlanError)
    return _snapshot(flags, owners, plan, _peers(plan.planned_values.outputs, TerraformPlanError))


def _taggable(plan: _Plan) -> list[dict[str, Any]]:
    return [
        {"address": r.address or f"{r.type}.{r.name}", "type": r.type, "tags_all": r.values["tags_all"] or {}}
        for r in plan.planned_values.root_module.resources
        if r.mode == "managed" and "tags_all" in r.values
    ]


def read_state(state_path: Path, plan_path: Path) -> Snapshot:
    """The deployed estate: Components and peer addresses from state, Declared Dependencies from the plan.

    State JSON carries no references, so they come from the plan's `configuration`.
    Raises OSError, TerraformStateError for the state and TerraformPlanError for the plan.
    """
    document = _json(state_path, TerraformStateError)
    if isinstance(document, dict) and "planned_values" in document:
        raise TerraformStateError("is a plan; --state needs `terraform show -json` with no plan file")
    try:
        state = _State.model_validate(document)
    except ValidationError as exc:
        raise TerraformStateError(f"not `terraform show -json` state output: {_problems(exc)}") from None
    deployed = state.values.root_module
    if deployed.child_modules:
        raise TerraformStateError(_CHILD_MODULES)
    if not any(resource.mode == "managed" for resource in deployed.resources):
        raise TerraformStateError("holds no resources; is the estate up?")
    flags, owners = _components(deployed.resources, TerraformStateError)
    peers = _peers(state.values.outputs, TerraformStateError)
    arns, ids = _managed(deployed.resources)
    snapshot = _snapshot(flags, owners, _plan(plan_path), peers)
    return snapshot.model_copy(update={"managed_arns": arns, "managed_ids": ids})


# Ids AWS makes for a managed resource, which Terraform records on it.
_MADE_FOR_MANAGED = (
    "default_security_group_id",
    "default_network_acl_id",
    "main_route_table_id",
    "default_route_table_id",
    "hosted_zone",
)


# Types whose state `id` is the AWS resource id and which record no `arn`.
_ID_IS_RESOURCE = {"aws_fis_experiment_template", "aws_route_table_association"}


def _managed(resources: list[_PlannedResource]) -> tuple[frozenset[str], frozenset[str]]:
    """The ARNs of the managed resources of state, and the ids AWS made for them."""
    arns: set[str] = set()
    ids: set[str] = set()
    for resource in resources:
        if resource.mode != "managed":
            continue
        for key in ("arn", "id"):
            value = resource.values.get(key)
            if isinstance(value, str) and value.startswith("arn:"):
                arns.add(value)
        if resource.type in _ID_IS_RESOURCE and isinstance(resource.values.get("id"), str):
            ids.add(resource.values["id"])
        ids.update(value for key in _MADE_FOR_MANAGED if isinstance(value := resource.values.get(key), str) and value)
    return frozenset(arns), frozenset(ids)


def _json(path: Path, error: type[ValueError]) -> Any:
    try:
        return json.loads(path.read_bytes())
    except (ValueError, RecursionError) as exc:
        raise error(f"not JSON: {exc}") from None


def _problems(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'document'}: {e['msg']}" for e in exc.errors())


def _plan(path: Path) -> _Plan:
    document = _json(path, TerraformPlanError)
    try:
        plan = _Plan.model_validate(document)
    except ValidationError as exc:
        raise TerraformPlanError(f"not `terraform show -json` plan output: {_problems(exc)}") from None
    if plan.errored:
        raise TerraformPlanError("is from a plan that errored, so it may be partial")
    if not plan.complete:
        raise TerraformPlanError("is an incomplete plan, such as a targeted one")
    if plan.configuration.root_module.module_calls:
        raise TerraformPlanError(_CHILD_MODULES)
    return plan


def _components(
    resources: list[_PlannedResource], error: type[ValueError]
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """The flag tags set on any resource of each Component, and the Components of each `type.name`."""
    flags: dict[str, set[str]] = {}
    owners: dict[str, set[str]] = {}  # over all instances of a resource
    for resource in resources:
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
            raise error(f"{address}: {_COMPONENT_TAG} tag {component!r} is not a kebab-case Component id") from None
        owners.setdefault(address, set()).add(component)
        flags.setdefault(component, set()).update(
            tag for tag in (_THIRD_PARTY_TAG, _ENTRY_POINT_TAG) if tags.get(tag) == "true"
        )
    return flags, owners


def _snapshot(
    flags: dict[str, set[str]],
    owners: dict[str, set[str]],
    plan: _Plan,
    peers: tuple[PeerComponent, ...] | None,
) -> Snapshot:
    """The Components of `owners` and the references between them in the plan's `configuration`."""
    edges: list[DeclaredEdge] = []
    for resource in plan.configuration.root_module.resources:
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
        peers=peers,
    )


def _peers(outputs: dict[str, dict[str, Any]], error: type[ValueError]) -> tuple[PeerComponent, ...] | None:
    """The peer table, or None when the input lacks it: Terraform omits an unknown output's value."""
    value = outputs.get(PEER_OUTPUT, {}).get("value")
    if value is None:
        return None
    try:
        return tuple(_PEERS.validate_python(value))
    except ValidationError:
        raise error(f"output {PEER_OUTPUT} is not a list of {{address, component}}") from None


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
