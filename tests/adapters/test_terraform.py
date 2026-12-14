"""`adapters.terraform`: which Components and Declared Dependencies a plan holds (AD-14)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from recoverable.adapters.terraform import TerraformPlanError, TerraformStateError, read_plan, read_state
from recoverable.core.model.graph import Snapshot
from tests.builders import peer_row
from tests.support import plans
from tests.support.plans import configured, plan, resource
from tests.support.repo_guards import fixture_leaks


def _read(tmp_path: Path, document: object) -> Snapshot:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return read_plan(path)


def _edges(snapshot: Snapshot) -> set[tuple[str, str]]:
    return {(edge.source, edge.target) for edge in snapshot.declared_edges if edge.source != edge.target}


def _flags(snapshot: Snapshot) -> dict[str, tuple[bool, bool]]:
    return {c.id: (c.third_party, c.entry_point) for c in snapshot.components}


@pytest.mark.p1
def test_components_come_from_tags_and_platform_is_excluded(tmp_path: Path) -> None:
    default_only = resource("aws_vpc.demo")
    default_only["values"] = {"tags": None, "tags_all": {"recoverable:component": "_platform"}}
    snapshot = _read(
        tmp_path,
        plan(
            [
                resource("aws_ecs_service.api", "api", entry_point="true"),
                resource("aws_ecs_task_definition.api", "api"),
                resource("aws_ecr_repository.card_network", "card-network", third_party="true"),
                resource("aws_ecs_cluster.demo", "_platform"),
                resource("aws_iam_role.execution"),
                default_only,
            ],
            [],
        ),
    )

    assert _flags(snapshot) == {"api": (False, True), "card-network": (True, False)}


@pytest.mark.p1
def test_only_ecs_expressions_declare_a_dependency(tmp_path: Path) -> None:
    snapshot = _read(
        tmp_path,
        plan(
            [
                resource("aws_ecs_task_definition.api", "api"),
                resource("aws_security_group.redis", "redis"),
                resource("aws_security_group.api", "api"),
                resource("aws_ssm_parameter.database_url", "postgres"),
            ],
            [
                configured("aws_ecs_task_definition.api", depends_on=["aws_ssm_parameter.database_url"]),
                # Points from callee to caller.
                configured("aws_security_group.redis", "aws_security_group.api.id"),
            ],
        ),
    )

    assert _edges(snapshot) == set()


@pytest.mark.p1
def test_indexed_references_and_nested_blocks_are_followed(tmp_path: Path) -> None:
    service = configured("aws_ecs_service.api", "local.url", "data.aws_x.y.arn", "var.z")
    service["expressions"]["network_configuration"] = [
        {"security_groups": {"references": ["aws_elasticache_cluster.redis.cache_nodes[0].address"]}}
    ]
    service["expressions"]["service_registries"] = [
        {"deeper": [{"registry_arn": {"references": ['aws_service_discovery_service.ledger_svc["a.b"].arn']}}]}
    ]
    service["expressions"]["name"] = {"constant_value": {"references": ["aws_db_instance.postgres"]}}

    snapshot = _read(
        tmp_path,
        plan(
            [
                resource("aws_ecs_service.api[0]", "api"),
                resource("aws_elasticache_cluster.redis", "redis"),
                resource('aws_service_discovery_service.ledger_svc["a.b"]', "ledger-svc"),
                resource("aws_db_instance.postgres", "postgres"),
            ],
            [service],
        ),
    )

    assert _edges(snapshot) == {("api", "redis"), ("api", "ledger-svc")}


@pytest.mark.p1
@pytest.mark.parametrize("tag", ["Payments_Svc", "", "api ", "_internal"])
def test_a_bad_component_tag_is_refused(tmp_path: Path, tag: str) -> None:
    with pytest.raises(TerraformPlanError, match=r"aws_ecs_service\.api: recoverable:component tag"):
        _read(tmp_path, plan([resource("aws_ecs_service.api", tag)], []))


def _without(key: str) -> dict[str, Any]:
    document = plans.two_service_plan()
    del document[key]
    return document


@pytest.mark.p1
@pytest.mark.parametrize(
    ("document", "problem"),
    [
        (_without("configuration"), "configuration: Field required"),
        (_without("planned_values"), "planned_values: Field required"),
        ([], "document: "),
        ({"configuration": {}, "planned_values": {}}, "root_module: Field required"),
    ],
    ids=["no-configuration", "no-planned-values", "not-an-object", "no-root-module"],
)
def test_a_document_that_is_not_a_plan_is_refused(tmp_path: Path, document: object, problem: str) -> None:
    with pytest.raises(TerraformPlanError, match=problem):
        _read(tmp_path, document)


@pytest.mark.p1
def test_bad_json_is_refused_and_a_missing_file_is_an_os_error(tmp_path: Path) -> None:
    path = tmp_path / "plan.json"
    with pytest.raises(FileNotFoundError):
        read_plan(path)
    path.write_text("{", encoding="utf-8")
    with pytest.raises(TerraformPlanError, match="not JSON"):
        read_plan(path)


@pytest.mark.p1
@pytest.mark.parametrize("section", ["configuration", "planned_values"])
def test_child_modules_are_refused(tmp_path: Path, section: str) -> None:
    document = plans.two_service_plan()
    key = {"configuration": "module_calls", "planned_values": "child_modules"}[section]
    document[section]["root_module"][key] = {"data": {}} if key == "module_calls" else [{"resources": []}]

    with pytest.raises(TerraformPlanError, match="child modules"):
        _read(tmp_path, document)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [("complete", False, "incomplete plan"), ("errored", True, "errored")],
)
def test_a_partial_plan_is_refused(tmp_path: Path, field: str, value: bool, problem: str) -> None:
    with pytest.raises(TerraformPlanError, match=problem):
        _read(tmp_path, {**plans.two_service_plan(), field: value})


@pytest.mark.p0
@pytest.mark.covers("3.1:AC-1")
def test_the_committed_plan_holds_the_estates_components_and_dependencies() -> None:
    snapshot = read_plan(plans.COMMITTED_PLAN)

    assert _flags(snapshot) == {
        "api": (False, True),
        "card-network": (True, False),
        "ledger-svc": (False, False),
        "payments-svc": (False, False),
        "postgres": (False, False),
        "redis": (False, False),
    }
    assert _edges(snapshot) == set(plans.COMMITTED_EDGES)


@pytest.mark.p1
@pytest.mark.covers("3.1:AC-2")
def test_the_committed_plan_is_scrubbed() -> None:
    text = plans.COMMITTED_PLAN.read_text(encoding="utf-8")

    assert "prior_state" not in json.loads(text)
    assert [leak for leak in fixture_leaks(plans.COMMITTED_PLAN.parent) if leak.startswith("plan.json")] == []
    assert ":assumed-role/" not in text and ":user/" not in text


def _with_peers(output: dict[str, Any]) -> dict[str, Any]:
    document = plans.two_service_plan()
    document["planned_values"]["outputs"] = {"data_peer_components": output}
    return document


@pytest.mark.p1
def test_the_peer_table_is_read_from_the_output(tmp_path: Path) -> None:
    table = [peer_row()]

    snapshot = _read(tmp_path, _with_peers({"sensitive": False, "value": table}))

    assert [(p.address, p.component) for p in snapshot.peers] == [("db.host", "postgres")]


@pytest.mark.p1
def test_an_absent_or_unknown_peer_table_is_none(tmp_path: Path) -> None:
    assert _read(tmp_path, plans.two_service_plan()).peers is None
    assert _read(tmp_path, _with_peers({"sensitive": False})).peers is None
    assert read_plan(plans.COMMITTED_PLAN).peers is None  # planned from an empty state


@pytest.mark.p1
@pytest.mark.parametrize(
    "value", [{}, "db.host", [{"address": "db.host"}], [peer_row(address=None, component="redis")]]
)
def test_a_peer_table_of_another_shape_is_refused(tmp_path: Path, value: object) -> None:
    with pytest.raises(TerraformPlanError, match="data_peer_components"):
        _read(tmp_path, _with_peers({"value": value}))


def _read_state(tmp_path: Path, state: object, plan: object) -> Snapshot:
    state_path, plan_path = tmp_path / "state.json", tmp_path / "plan.json"
    for path, document in ((state_path, state), (plan_path, plan)):
        path.write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
    return read_state(state_path, plan_path)


@pytest.mark.p0
def test_state_gives_components_and_peers_and_the_plan_gives_declared_edges(tmp_path: Path) -> None:
    peers = [peer_row("db.example", "ledger-svc")]
    deployed = plans.state_of(plans.two_service_plan())
    deployed["values"]["outputs"] = {"data_peer_components": {"value": peers}}
    proposed = plans.two_service_plan()
    proposed["planned_values"]["root_module"]["resources"].append(
        plans.resource("aws_ecs_service.config_svc", "config-svc")
    )

    snapshot = _read_state(tmp_path, deployed, proposed)

    assert _flags(snapshot) == {"api": (False, True), "ledger-svc": (False, False)}
    assert _edges(snapshot) == {("api", "ledger-svc")}
    assert [(p.address, p.component) for p in snapshot.peers] == [("db.example", "ledger-svc")]


@pytest.mark.p1
@pytest.mark.parametrize(
    ("state", "problem"),
    [
        ("{", "not JSON"),
        ({}, "format_version"),
        (plans.two_service_plan(), "is a plan"),
        ({"format_version": "1.0"}, "is the estate up"),
        ({"format_version": "1.0", "values": {"root_module": {}}}, "is the estate up"),
        ({"format_version": "1.0", "values": {"root_module": {"child_modules": [{}]}}}, "child modules"),
    ],
    ids=["not-json", "not-state", "a-plan", "destroyed", "no-resources", "child-modules"],
)
def test_unusable_state_is_refused(tmp_path: Path, state: object, problem: str) -> None:
    with pytest.raises(TerraformStateError, match=problem):
        _read_state(tmp_path, state, plans.two_service_plan())


@pytest.mark.p1
def test_a_bad_plan_beside_good_state_is_the_plans_fault(tmp_path: Path) -> None:
    with pytest.raises(TerraformPlanError, match="not JSON"):
        _read_state(tmp_path, plans.state_of(plans.two_service_plan()), "{")


@pytest.mark.p1
def test_state_lists_the_arns_of_managed_resources_and_the_ids_aws_made_for_them(tmp_path: Path) -> None:
    document = plans.state_of(plans.two_service_plan())
    resources = document["values"]["root_module"]["resources"]
    resources[0]["values"]["arn"] = "arn:aws:ecs:us-east-1:1:task-definition/api:1"
    resources[1]["values"]["id"] = "arn:aws:ecs:us-east-1:1:service/c/api"
    resources[2]["values"]["id"] = "srv-not-an-arn"
    resources.append({**plans.resource("aws_fis_experiment_template.x"), "values": {"id": "EXTabc"}})
    resources.append(
        {
            **plans.resource("aws_vpc.demo"),
            "values": {"default_security_group_id": "sg-0abc", "main_route_table_id": "rtb-0abc"},
        }
    )
    resources.append({**plans.resource("aws_route_table_association.x"), "values": {"id": "rtbassoc-0abc"}})
    resources.append(
        {**plans.resource("aws_service_discovery_private_dns_namespace.x"), "values": {"hosted_zone": "Z0abc"}}
    )
    state, plan_path = tmp_path / "state.json", tmp_path / "plan.json"
    state.write_text(json.dumps(document), encoding="utf-8")
    plan_path.write_text(json.dumps(plans.two_service_plan()), encoding="utf-8")

    snapshot = read_state(state, plan_path)

    assert snapshot.managed_arns == {
        "arn:aws:ecs:us-east-1:1:task-definition/api:1",
        "arn:aws:ecs:us-east-1:1:service/c/api",
    }
    assert snapshot.managed_ids == {"sg-0abc", "rtb-0abc", "EXTabc", "rtbassoc-0abc", "Z0abc"}


@pytest.mark.covers("11.5:verify")
def test_planned_resources_list_address_type_and_tags_all_of_taggable_resources_only(tmp_path: Path) -> None:
    from recoverable.adapters.terraform import planned_resources

    taggable = resource("aws_s3_bucket.logs")
    taggable["values"] = {"tags_all": {"recoverable:demo": "true"}}
    untagged = resource("aws_sqs_queue.q")
    untagged["values"] = {"tags_all": None}
    untaggable = resource("aws_iam_role_policy_attachment.x")
    untaggable["values"] = {}
    data = resource("aws_caller_identity.me")
    data["mode"] = "data"
    data["values"] = {"tags_all": {}}
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan([taggable, untagged, untaggable, data], [])), encoding="utf-8")

    assert planned_resources(path) == [
        {"address": "aws_s3_bucket.logs", "type": "aws_s3_bucket", "tags_all": {"recoverable:demo": "true"}},
        {"address": "aws_sqs_queue.q", "type": "aws_sqs_queue", "tags_all": {}},
    ]


@pytest.mark.covers("11.5:verify")
def test_the_committed_plan_has_no_untagged_taggable_resource() -> None:
    from recoverable.adapters.terraform import planned_resources

    found = planned_resources(plans.COMMITTED_PLAN)
    assert found and all(r["tags_all"].get("recoverable:demo") == "true" for r in found)


def test_one_read_gives_the_snapshot_and_the_resources_of_the_two_separate_reads(tmp_path: Path) -> None:
    from recoverable.adapters.terraform import planned_resources, planned_values, read_plan_with_resources

    snapshot, resources, values = read_plan_with_resources(plans.COMMITTED_PLAN)
    assert snapshot == read_plan(plans.COMMITTED_PLAN)
    assert resources == planned_resources(plans.COMMITTED_PLAN)
    assert values == planned_values(plans.COMMITTED_PLAN)
    nested = tmp_path / "nested.json"
    nested.write_text(json.dumps({**plan([], []), "planned_values": {"root_module": {"child_modules": [{}]}}}))
    with pytest.raises(TerraformPlanError, match="child modules"):
        read_plan_with_resources(nested)


def test_planned_values_key_each_managed_resource_by_address_with_its_component() -> None:
    from recoverable.adapters.terraform import planned_values

    values = planned_values(plans.COMMITTED_PLAN)
    postgres = values["aws_db_instance.postgres"]
    assert postgres["type"] == "aws_db_instance" and postgres["component"] == "postgres"
    assert postgres["values"]["identifier"] == "recoverable-postgres"
    assert values["aws_ecs_cluster.demo"]["component"] is None  # _platform
    assert values["aws_iam_role_policy.fis_experiment"]["component"] is None  # untagged
    assert all(address.count(".") >= 1 for address in values)


def test_planned_values_refuse_child_modules(tmp_path: Path) -> None:
    from recoverable.adapters.terraform import planned_values

    nested = tmp_path / "nested.json"
    nested.write_text(json.dumps({**plan([], []), "planned_values": {"root_module": {"child_modules": [{}]}}}))
    with pytest.raises(TerraformPlanError, match="child modules"):
        planned_values(nested)
