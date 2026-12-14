"""Small hand-written `terraform show -json` plans, and the committed real one."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

COMMITTED_PLAN = Path(__file__).resolve().parents[1] / "fixtures/estate/plan.json"

COMMITTED_EDGES = [
    ("api", "ledger-svc"),
    ("api", "payments-svc"),
    ("ledger-svc", "postgres"),
    ("payments-svc", "card-network"),
    ("payments-svc", "ledger-svc"),
    ("payments-svc", "redis"),
]


def resource(address: str, component: str | None = None, **tags: str) -> dict[str, Any]:
    """A planned resource such as `aws_ecs_service.api` or `aws_subnet.public[0]`."""
    resource_type, name = address.split("[")[0].split(".")
    if component is not None:
        tags = {
            "recoverable:component": component,
            **{f"recoverable:{k.replace('_', '-')}": v for k, v in tags.items()},
        }
    return {"address": address, "mode": "managed", "type": resource_type, "name": name, "values": {"tags": tags}}


def configured(address: str, *references: str, **extra: Any) -> dict[str, Any]:
    """A configuration resource whose one expression holds `references`."""
    resource_type, name = address.split(".")
    return {
        "address": address,
        "mode": "managed",
        "type": resource_type,
        "name": name,
        "expressions": {"container_definitions": {"references": list(references)}},
        **extra,
    }


def plan(planned: list[dict[str, Any]], configuration: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "format_version": "1.2",
        "planned_values": {"root_module": {"resources": planned}},
        "configuration": {"root_module": {"resources": configuration}},
    }


def two_service_plan() -> dict[str, Any]:
    """`api` calls `ledger-svc`; `api` is the entry point."""
    return plan(
        [
            resource("aws_ecs_task_definition.api", "api"),
            resource("aws_ecs_service.api", "api", entry_point="true"),
            resource("aws_service_discovery_service.ledger_svc", "ledger-svc"),
        ],
        [configured("aws_ecs_task_definition.api", "aws_service_discovery_service.ledger_svc.name")],
    )


def state_of(document: dict[str, Any]) -> dict[str, Any]:
    """`terraform show -json` of the state a plan would leave, from its planned values."""
    planned = document["planned_values"]
    return {
        "format_version": "1.0",
        "values": {"outputs": planned.get("outputs", {}), "root_module": planned["root_module"]},
    }


def with_config_svc(document: dict[str, Any], behind: str = "api") -> dict[str, Any]:
    """A copy of `document` with a `config-svc` Component that `behind` calls: a hand-made head plan.

    Only story 6.5's real pull request proves the check against Terraform's own output.
    """
    head = copy.deepcopy(document)
    head["planned_values"]["root_module"]["resources"].append(
        resource("aws_ecs_task_definition.config_svc", "config-svc")
    )
    for entry in head["configuration"]["root_module"]["resources"]:
        if entry["address"] == f"aws_ecs_task_definition.{behind.replace('-', '_')}":
            entry["expressions"]["container_definitions"]["references"].append("aws_ecs_task_definition.config_svc")
            return head
    raise ValueError(f"the plan has no task definition for {behind!r}")


def with_planned_resource(document: dict[str, Any], address: str, tags_all: dict[str, str] | None) -> dict[str, Any]:
    """A copy of `document` plus one root-module resource at `address` (`type.name`) whose `tags_all` is `tags_all`, or with no such key when None."""
    head = copy.deepcopy(document)
    resource_type, name = address.split(".")
    values = {} if tags_all is None else {"tags_all": tags_all}
    head["planned_values"]["root_module"]["resources"].append(
        {"address": address, "mode": "managed", "type": resource_type, "name": name, "values": values}
    )
    return head
