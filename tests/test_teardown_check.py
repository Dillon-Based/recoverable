"""The teardown check over canned AWS responses; nothing here reaches AWS."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from scripts.teardown_check import VERIFIERS, AwsError, main

ACCOUNT = "000000000000"
BOOTSTRAP = [{"Key": "recoverable:layer", "Value": "bootstrap"}]

# What an account with nothing in it answers to the tag query and the sweep.
EMPTY_ACCOUNT = {
    "resourcegroupstaggingapi get-resources": {"ResourceTagMappingList": []},
    "ec2 describe-network-interfaces": {"NetworkInterfaces": []},
    "ec2 describe-addresses": {"Addresses": []},
    "ec2 describe-nat-gateways": {"NatGateways": []},
    "rds describe-db-snapshots": {"DBSnapshots": []},
    "rds describe-db-cluster-snapshots": {"DBClusterSnapshots": []},
    "elasticache describe-snapshots": {"Snapshots": []},
    "elasticache describe-serverless-cache-snapshots": {"ServerlessCacheSnapshots": []},
    "elbv2 describe-load-balancers": {"LoadBalancers": []},
    "elb describe-load-balancers": {"LoadBalancerDescriptions": []},
}


def _arn(service: str, resource: str, region: str = "us-east-1") -> str:
    return f"arn:aws:{service}:{region}:{ACCOUNT}:{resource}"


def _nat_gateways(gateway_id: str, state: str, tags: list[dict[str, str]] | None = None) -> dict:
    """An `ec2 describe-nat-gateways` response holding one gateway, tagged when `tags` is given."""
    gateway: dict = {"NatGatewayId": gateway_id, "State": state}
    if tags is not None:
        gateway["Tags"] = tags
    return {"NatGateways": [gateway]}


def _tasks(*statuses: str, failures: tuple[str, ...] = ()) -> dict:
    """An `ecs describe-tasks` response: one task per last status, one failure per reason."""
    return {"tasks": [{"lastStatus": s} for s in statuses], "failures": [{"reason": r} for r in failures]}


def _tagged(*arns: str, tags: list[dict] | None = None) -> dict:
    tags = [{"Key": "recoverable:demo", "Value": "true"}] if tags is None else tags
    return {"ResourceTagMappingList": [{"ResourceARN": arn, "Tags": tags} for arn in arns]}


def _error(code: str, message: str = "stub") -> AwsError:
    return AwsError(["stub"], f"An error occurred ({code}) when calling the Op operation: {message}")


class FakeAws:
    """Answers `<service> <operation>`; an exception value is raised. A call
    nothing here expects fails the test. `<service> <operation> <id>` answers
    only a call with arguments, leaving the sweep's bare call alone."""

    def __init__(self, responses: dict | None = None) -> None:
        self.responses = {**EMPTY_ACCOUNT, **(responses or {})}
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> dict:
        self.calls.append(list(args))
        call = f"{args[0]} {args[1]}"
        by_id = f"{call} <id>"
        response = self.responses[by_id if len(args) > 2 and by_id in self.responses else call]
        if isinstance(response, Exception):
            raise response
        return response


def _run(capsys: pytest.CaptureFixture[str], responses: dict | None = None) -> tuple[int, str, str]:
    code = main(FakeAws(responses))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.p1
@pytest.mark.covers("1.10:AC-1")
def test_empty_account_is_clean(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run(capsys)

    assert code == 0
    assert "clean" in out


# Each verified type: (ARN, call, "still exists" response, "gone" response or error).
CASES = {
    ("ec2", "vpc"): (_arn("ec2", "vpc/vpc-1"), "ec2 describe-vpcs", {"Vpcs": [{}]}, {"Vpcs": []}),
    ("ec2", "subnet"): (_arn("ec2", "subnet/subnet-1"), "ec2 describe-subnets", {"Subnets": [{}]}, {"Subnets": []}),
    ("ec2", "security-group"): (
        _arn("ec2", "security-group/sg-1"),
        "ec2 describe-security-groups",
        {"SecurityGroups": [{}]},
        {"SecurityGroups": []},
    ),
    ("ec2", "route-table"): (
        _arn("ec2", "route-table/rtb-1"),
        "ec2 describe-route-tables",
        {"RouteTables": [{}]},
        {"RouteTables": []},
    ),
    ("ec2", "internet-gateway"): (
        _arn("ec2", "internet-gateway/igw-1"),
        "ec2 describe-internet-gateways",
        {"InternetGateways": [{}]},
        {"InternetGateways": []},
    ),
    ("ec2", "network-interface"): (
        _arn("ec2", "network-interface/eni-1"),
        "ec2 describe-network-interfaces",
        {"NetworkInterfaces": [{"NetworkInterfaceId": "eni-1"}]},
        {"NetworkInterfaces": []},
    ),
    ("ec2", "elastic-ip"): (
        _arn("ec2", "elastic-ip/eipalloc-1"),
        "ec2 describe-addresses",
        {"Addresses": [{"AllocationId": "eipalloc-1"}]},
        {"Addresses": []},
    ),
    ("ec2", "natgateway"): (
        _arn("ec2", "natgateway/nat-1"),
        "ec2 describe-nat-gateways",
        _nat_gateways("nat-1", "available"),
        _nat_gateways("nat-1", "deleted"),
    ),
    ("ecs", "cluster"): (
        _arn("ecs", "cluster/demo"),
        "ecs describe-clusters",
        {"clusters": [{"status": "ACTIVE"}], "failures": []},
        {"clusters": [{"status": "INACTIVE"}], "failures": []},
    ),
    ("ecs", "service"): (
        _arn("ecs", "service/demo/api"),
        "ecs describe-services",
        {"services": [{"status": "DRAINING"}], "failures": []},
        {"services": [{"status": "INACTIVE"}], "failures": []},
    ),
    ("ecs", "task"): (_arn("ecs", "task/demo/abc"), "ecs describe-tasks", _tasks("DEPROVISIONING"), _tasks("STOPPED")),
    ("ecs", "task-definition"): (
        _arn("ecs", "task-definition/api:1"),
        "ecs describe-task-definition",
        {"taskDefinition": {"status": "ACTIVE"}},
        {"taskDefinition": {"status": "INACTIVE"}},
    ),
    ("ecr", "repository"): (
        _arn("ecr", "repository/api"),
        "ecr describe-repositories",
        {"repositories": [{}]},
        _error("RepositoryNotFoundException"),
    ),
    ("elasticloadbalancing", "loadbalancer"): (
        _arn("elasticloadbalancing", "loadbalancer/app/demo/1"),
        "elbv2 describe-load-balancers",
        {"LoadBalancers": [{"LoadBalancerArn": _arn("elasticloadbalancing", "loadbalancer/app/demo/1")}]},
        _error("LoadBalancerNotFound"),
    ),
    ("elasticloadbalancing", "targetgroup"): (
        _arn("elasticloadbalancing", "targetgroup/api/1"),
        "elbv2 describe-target-groups",
        {"TargetGroups": [{}]},
        _error("TargetGroupNotFound"),
    ),
    ("elasticloadbalancing", "listener"): (
        _arn("elasticloadbalancing", "listener/app/demo/1/2"),
        "elbv2 describe-listeners",
        {"Listeners": [{}]},
        _error("ListenerNotFound"),
    ),
    ("rds", "db"): (
        _arn("rds", "db:postgres"),
        "rds describe-db-instances",
        {"DBInstances": [{}]},
        _error("DBInstanceNotFound"),
    ),
    ("rds", "subgrp"): (
        _arn("rds", "subgrp:postgres"),
        "rds describe-db-subnet-groups",
        {"DBSubnetGroups": [{}]},
        _error("DBSubnetGroupNotFoundFault"),
    ),
    ("rds", "snapshot"): (
        _arn("rds", "snapshot:final"),
        "rds describe-db-snapshots",
        {"DBSnapshots": [{"DBSnapshotArn": _arn("rds", "snapshot:final")}]},
        _error("DBSnapshotNotFound"),
    ),
    ("rds", "cluster-snapshot"): (
        _arn("rds", "cluster-snapshot:final"),
        "rds describe-db-cluster-snapshots",
        {"DBClusterSnapshots": [{"DBClusterSnapshotArn": _arn("rds", "cluster-snapshot:final")}]},
        _error("DBClusterSnapshotNotFoundFault"),
    ),
    ("elasticache", "cluster"): (
        _arn("elasticache", "cluster:redis"),
        "elasticache describe-cache-clusters",
        {"CacheClusters": [{}]},
        _error("CacheClusterNotFound"),
    ),
    ("elasticache", "subnetgroup"): (
        _arn("elasticache", "subnetgroup:redis"),
        "elasticache describe-cache-subnet-groups",
        {"CacheSubnetGroups": [{}]},
        _error("CacheSubnetGroupNotFoundFault"),
    ),
    ("elasticache", "snapshot"): (
        _arn("elasticache", "snapshot:redis-final"),
        "elasticache describe-snapshots",
        {"Snapshots": [{"ARN": _arn("elasticache", "snapshot:redis-final")}]},
        {"Snapshots": []},
    ),
    ("logs", "log-group"): (
        _arn("logs", "log-group:/recoverable/api"),
        "logs describe-log-groups",
        {"logGroups": [{"logGroupName": "/recoverable/api"}]},
        {"logGroups": [{"logGroupName": "/recoverable/api-other"}]},
    ),
    ("servicediscovery", "namespace"): (
        _arn("servicediscovery", "namespace/ns-1"),
        "servicediscovery get-namespace",
        {"Namespace": {"Id": "ns-1"}},
        _error("NamespaceNotFound"),
    ),
    ("servicediscovery", "service"): (
        _arn("servicediscovery", "service/srv-1"),
        "servicediscovery get-service",
        {"Service": {"Id": "srv-1"}},
        _error("ServiceNotFound"),
    ),
    ("ssm", "parameter"): (
        _arn("ssm", "parameter/recoverable/planted"),
        "ssm describe-parameters",
        {"Parameters": [{}]},
        {"Parameters": []},
    ),
    ("iam", "policy"): (
        _arn("iam", "policy/sidecar", region=""),
        "iam get-policy",
        {"Policy": {"PolicyName": "sidecar"}},
        _error("NoSuchEntity"),
    ),
    ("fis", "experiment-template"): (
        _arn("fis", "experiment-template/EXT1"),
        "fis get-experiment-template",
        {"experimentTemplate": {"id": "EXT1"}},
        _error("ResourceNotFoundException"),
    ),
    ("fis", "experiment"): (
        _arn("fis", "experiment/EXP1"),
        "fis get-experiment",
        {"experiment": {"state": {"status": "running"}}},
        {"experiment": {"state": {"status": "completed"}}},
    ),
}


def _case_responses(arn: str, call: str, response: object) -> dict:
    if isinstance(response, Exception) and call in EMPTY_ACCOUNT:
        call = f"{call} <id>"  # only a lookup by id reports "not found"
    responses = {"resourcegroupstaggingapi get-resources": _tagged(arn), call: response}
    # The sweep asks for these snapshots' and load balancers' tags as well.
    responses["elasticache list-tags-for-resource"] = {"TagList": []}
    responses["elbv2 describe-tags"] = {"TagDescriptions": [{"ResourceArn": arn, "Tags": []}]}
    return responses


@pytest.mark.p1
def test_every_verified_type_has_a_case() -> None:
    assert CASES.keys() == VERIFIERS.keys()


@pytest.mark.p1
@pytest.mark.parametrize(("arn", "call", "exists", "gone"), CASES.values(), ids=map("-".join, CASES))
@pytest.mark.covers("1.1:AC-3", "1.2:AC-4", "1.9:AC-4", "1.10:AC-2", "1.10:AC-3")
def test_tagged_resource_that_still_exists_is_listed_once(
    capsys: pytest.CaptureFixture[str], arn: str, call: str, exists: dict, gone: object
) -> None:
    code, out, _ = _run(capsys, _case_responses(arn, call, exists))

    assert code == 1
    assert out.count(arn) == 1
    assert "1 still in us-east-1" in out
    assert "unverified" not in out


@pytest.mark.p1
@pytest.mark.parametrize(("arn", "call", "exists", "gone"), CASES.values(), ids=map("-".join, CASES))
@pytest.mark.covers("1.2:AC-4", "1.10:AC-3")
def test_ghost_of_a_deleted_resource_is_clean(
    capsys: pytest.CaptureFixture[str], arn: str, call: str, exists: dict, gone: object
) -> None:
    code, out, _ = _run(capsys, _case_responses(arn, call, gone))

    assert code == 0, out


@pytest.mark.p1
@pytest.mark.parametrize("status", ["completed", "stopped", "failed", "cancelled"])
def test_finished_fis_experiment_is_history_not_a_leftover(capsys: pytest.CaptureFixture[str], status: str) -> None:
    arn = _arn("fis", "experiment/EXP1")
    response = {"experiment": {"state": {"status": status}}}
    responses = _case_responses(arn, "fis get-experiment", response)

    code, out, _ = _run(capsys, responses)

    assert code == 0, out


@pytest.mark.p1
def test_fis_experiment_that_no_longer_exists_is_clean(capsys: pytest.CaptureFixture[str]) -> None:
    arn = _arn("fis", "experiment/EXP1")

    gone = _error("ResourceNotFoundException")

    code, out, _ = _run(capsys, _case_responses(arn, "fis get-experiment", gone))

    assert code == 0, out


@pytest.mark.p1
@pytest.mark.parametrize(
    ("resource", "call", "response"),
    [
        (
            "task-definition/api:1",
            "ecs describe-task-definition",
            _error("ClientException", "Unable to describe task definition."),
        ),
        ("service/demo/api", "ecs describe-services", _error("ClusterNotFoundException")),
        ("task/demo/abc", "ecs describe-tasks", _tasks(failures=("MISSING",))),
        ("cluster/demo", "ecs describe-clusters", {"clusters": [], "failures": [{"reason": "MISSING"}]}),
    ],
    ids=["deleted-task-definition", "cluster-gone", "task-missing", "cluster-missing"],
)
@pytest.mark.covers("1.10:AC-3")
def test_ecs_ghost_the_service_no_longer_knows_is_clean(
    capsys: pytest.CaptureFixture[str], resource: str, call: str, response: object
) -> None:
    code, out, _ = _run(capsys, _case_responses(_arn("ecs", resource), call, response))

    assert code == 0, out


@pytest.mark.p1
@pytest.mark.parametrize(
    ("call", "response"),
    [
        ("ec2 describe-addresses", {"Addresses": [{"AllocationId": "eipalloc-9"}]}),
        ("ec2 describe-network-interfaces", {"NetworkInterfaces": [{"NetworkInterfaceId": "eni-9"}]}),
        ("ec2 describe-nat-gateways", _nat_gateways("nat-9", "available")),
        ("rds describe-db-snapshots", {"DBSnapshots": [{"DBSnapshotArn": _arn("rds", "snapshot:rds:old-9")}]}),
        (
            "rds describe-db-cluster-snapshots",
            {"DBClusterSnapshots": [{"DBClusterSnapshotArn": _arn("rds", "cluster-snapshot:old-9")}]},
        ),
    ],
    ids=["eip", "eni", "nat-gateway", "db-snapshot", "cluster-snapshot"],
)
def test_untagged_billable_resource_is_listed(capsys: pytest.CaptureFixture[str], call: str, response: dict) -> None:
    code, out, _ = _run(capsys, {call: response})

    assert code == 1
    assert "-9" in out


SERVERLESS_SNAPSHOT = _arn("elasticache", "serverlesscachesnapshot:serverless-9")


def _serverless_snapshot(tags: list[dict]) -> dict:
    return {
        "elasticache describe-serverless-cache-snapshots": {"ServerlessCacheSnapshots": [{"ARN": SERVERLESS_SNAPSHOT}]},
        "elasticache list-tags-for-resource": {"TagList": tags},
    }


@pytest.mark.p1
@pytest.mark.parametrize("demo_tagged", [False, True], ids=["untagged", "demo-tagged"])
def test_serverless_cache_snapshot_is_listed_once(capsys: pytest.CaptureFixture[str], demo_tagged: bool) -> None:
    responses = _serverless_snapshot(tags=[])
    if demo_tagged:
        responses["resourcegroupstaggingapi get-resources"] = _tagged(SERVERLESS_SNAPSHOT)

    code, out, _ = _run(capsys, responses)

    assert code == 1
    assert out.count(SERVERLESS_SNAPSHOT) == 1
    assert "1 still in us-east-1" in out


def _balancers_and_cache_snapshot(tags: list[dict]) -> dict:
    balancer = _arn("elasticloadbalancing", "loadbalancer/app/other/9")
    return {
        "elasticache describe-snapshots": {"Snapshots": [{"ARN": _arn("elasticache", "snapshot:cache-9")}]},
        "elasticache list-tags-for-resource": {"TagList": tags},
        "elbv2 describe-load-balancers": {"LoadBalancers": [{"LoadBalancerArn": balancer}]},
        "elbv2 describe-tags": {"TagDescriptions": [{"ResourceArn": balancer, "Tags": tags}]},
        "elb describe-load-balancers": {"LoadBalancerDescriptions": [{"LoadBalancerName": "classic-9"}]},
        "elb describe-tags": {"TagDescriptions": [{"LoadBalancerName": "classic-9", "Tags": tags}]},
    }


@pytest.mark.p1
def test_untagged_cache_snapshot_and_both_kinds_of_load_balancer_are_listed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, _ = _run(capsys, _balancers_and_cache_snapshot(tags=[]))

    assert code == 1
    assert "snapshot:cache-9" in out
    assert "loadbalancer/app/other/9" in out
    assert "loadbalancer/classic-9" in out


@pytest.mark.p1
def test_load_balancer_tags_are_asked_for_in_batches_of_twenty() -> None:
    names = [f"classic-{n}" for n in range(21)]
    fake = FakeAws(
        {
            "elb describe-load-balancers": {"LoadBalancerDescriptions": [{"LoadBalancerName": name} for name in names]},
            "elb describe-tags": {"TagDescriptions": []},
        }
    )

    main(fake)

    batches = [call[3:] for call in fake.calls if call[:2] == ["elb", "describe-tags"]]
    assert batches == [names[:20], names[20:]]


@pytest.mark.p1
@pytest.mark.covers("1.1:AC-3", "1.5:AC-5", "1.10:AC-1")
def test_bootstrap_resources_are_not_listed(capsys: pytest.CaptureFixture[str]) -> None:
    responses = _balancers_and_cache_snapshot(tags=BOOTSTRAP)
    responses |= _serverless_snapshot(tags=BOOTSTRAP)
    responses |= {
        # `s3` has no verifier, so only the tag keeps it out.
        "resourcegroupstaggingapi get-resources": _tagged("arn:aws:s3:::state-bucket", tags=BOOTSTRAP),
        "ec2 describe-network-interfaces": {
            "NetworkInterfaces": [{"NetworkInterfaceId": "eni-1", "TagSet": BOOTSTRAP}]
        },
        "ec2 describe-addresses": {"Addresses": [{"AllocationId": "eipalloc-1", "Tags": BOOTSTRAP}]},
        "ec2 describe-nat-gateways": _nat_gateways("nat-1", "available", BOOTSTRAP),
        "rds describe-db-snapshots": {
            "DBSnapshots": [{"DBSnapshotArn": _arn("rds", "snapshot:a"), "TagList": BOOTSTRAP}]
        },
        "rds describe-db-cluster-snapshots": {
            "DBClusterSnapshots": [{"DBClusterSnapshotArn": _arn("rds", "cluster-snapshot:a"), "TagList": BOOTSTRAP}]
        },
    }

    code, out, _ = _run(capsys, responses)

    assert code == 0, out


@pytest.mark.p1
@pytest.mark.parametrize(
    "arn",
    [_arn("sqs", "queue-name"), _arn("ec2", "volume/vol-1")],
    ids=["unknown-service", "unknown-ec2-type"],
)
@pytest.mark.covers("1.10:AC-2")
def test_tagged_type_without_a_verifier_is_listed_as_unverified(capsys: pytest.CaptureFixture[str], arn: str) -> None:
    code, out, _ = _run(capsys, {"resourcegroupstaggingapi get-resources": _tagged(arn)})

    assert code == 1
    assert f"{arn} (unverified" in out


@pytest.mark.p1
@pytest.mark.parametrize(
    "call",
    [*EMPTY_ACCOUNT, "rds describe-db-instances"],
)
@pytest.mark.parametrize("error_code", ["ExpiredToken", "AccessDenied", "Throttling"])
@pytest.mark.covers("1.10:AC-2")
def test_failed_aws_call_is_never_clean(capsys: pytest.CaptureFixture[str], call: str, error_code: str) -> None:
    failure = AwsError(call.split(), f"An error occurred ({error_code}) when calling it: no")
    responses = {"resourcegroupstaggingapi get-resources": _tagged(_arn("rds", "db:postgres"))}
    responses["rds describe-db-instances"] = {"DBInstances": [{}]}
    responses[call] = failure

    code, out, err = _run(capsys, responses)

    assert code == 2
    assert f"`aws {call}` failed" in err
    assert "clean." not in out


@pytest.mark.p1
@pytest.mark.parametrize(
    ("resource", "call", "response"),
    [
        ("task-definition/api:1", "ecs describe-task-definition", _error("ClientException", "User is not authorized")),
        ("task/demo/abc", "ecs describe-tasks", _tasks(failures=("ACCESS_DENIED",))),
    ],
    ids=["other-client-exception", "failure-inside-a-successful-call"],
)
def test_ecs_problem_that_is_not_not_found_is_never_clean(
    capsys: pytest.CaptureFixture[str], resource: str, call: str, response: object
) -> None:
    code, _, _ = _run(capsys, _case_responses(_arn("ecs", resource), call, response))

    assert code == 2


@pytest.mark.p1
@pytest.mark.parametrize(
    ("aws_stub", "expected"),
    [
        ('echo "An error occurred (AccessDenied) when calling X: no" >&2; exit 254', "AccessDenied"),
        ("exit 0", "unreadable output"),
        (None, "aws"),
    ],
    ids=["non-zero-exit", "no-output", "cli-not-installed"],
)
def test_real_runner_turns_cli_failures_into_exit_2(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    aws_stub: str | None,
    expected: str,
) -> None:
    if aws_stub is not None:
        stub = tmp_path / "aws"
        stub.write_text(f"#!/bin/sh\n{aws_stub}\n")
        stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    assert main() == 2
    assert expected in capsys.readouterr().err


@pytest.mark.p1
@pytest.mark.covers("1.10:AC-2")
def test_the_make_target_fails_and_lists_a_planted_resource(repo_root: Path, tmp_path: Path) -> None:
    """`make teardown-check` itself, over a stub `aws` that holds one tagged queue made by hand."""
    planted = "arn:aws:sqs:us-east-1:123456789012:planted-by-hand"
    responses = {**EMPTY_ACCOUNT, "resourcegroupstaggingapi get-resources": _tagged(planted)}
    stub = tmp_path / "aws"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"responses = {responses!r}\n"
        "print(json.dumps(responses[' '.join(sys.argv[1:3])]))\n"
    )
    stub.chmod(0o755)

    done = subprocess.run(
        ["make", "teardown-check"],
        cwd=repo_root,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert done.returncode != 0
    assert planted in done.stdout
