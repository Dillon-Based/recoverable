"""List whatever the demo estate left behind in us-east-1. Read-only.

    uv run python scripts/teardown_check.py

Exit 0 means clean, 1 means something still exists, 2 means an AWS call failed
so nothing can be concluded.

Two sources are combined. The Resource Groups Tagging API gives everything
tagged `recoverable:demo`, but it also returns deleted resources, so each ARN is
confirmed with its owning service. A sweep then lists the billable types in the
region, tagged or not. Anything tagged `recoverable:layer = bootstrap` stays.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence

REGION = "us-east-1"
DEMO_TAG = "recoverable:demo"
BOOTSTRAP_TAG = {"Key": "recoverable:layer", "Value": "bootstrap"}
TAG_BATCH = 20  # most load balancers one `describe-tags` call accepts

# Runs `aws <args>` and returns the parsed JSON, or raises AwsError.
Runner = Callable[[Sequence[str]], dict]
# (runner, ARN, resource id) -> whether the resource still exists.
Verifier = Callable[[Runner, str, str], bool]


class AwsError(Exception):
    def __init__(self, args: Sequence[str], message: str) -> None:
        super().__init__(f"`aws {' '.join(args)}` failed: {message}")
        match = re.search(r"An error occurred \(([\w.]+)\)", message)
        self.code = match[1] if match else ""
        self.message = message


def aws_cli(args: Sequence[str]) -> dict:
    command = ["aws", *args, "--region", REGION, "--output", "json", "--no-cli-auto-prompt"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        raise AwsError(args, str(error)) from error
    if result.returncode != 0:
        raise AwsError(args, result.stderr.strip() or f"exit {result.returncode}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AwsError(args, f"unreadable output: {error}") from error


# --- Verifiers: does a tagged ARN still exist? ----------------------------------


def _lookup(runner: Runner, args: Sequence[str], key: str, gone: str = "") -> bool:
    """Whether `args` returns anything under `key`; error code `gone` means no."""
    try:
        return bool(runner(args)[key])
    except AwsError as error:
        if gone and error.code == gone:
            return False
        raise


def _named(command: str, option: str, key: str, gone: str) -> Verifier:
    """A describe or get call that takes the resource id."""
    return lambda runner, arn, rid: _lookup(runner, [*command.split(), option, rid], key, gone)


def _by_arn(command: str, option: str, key: str, gone: str) -> Verifier:
    return lambda runner, arn, rid: _lookup(runner, [*command.split(), option, arn], key, gone)


def _ec2(operation: str, filter_name: str, key: str) -> Verifier:
    # A filter returns an empty list for a missing id; the `--*-ids` options
    # raise a different error code per type.
    return lambda runner, arn, rid: _lookup(
        runner, ["ec2", operation, "--filters", f"Name={filter_name},Values={rid}"], key
    )


def _nat_gateway(runner: Runner, arn: str, rid: str) -> bool:
    found = runner(["ec2", "describe-nat-gateways", "--filter", f"Name=nat-gateway-id,Values={rid}"])
    return any(gateway["State"] != "deleted" for gateway in found["NatGateways"])


def _ecs_entries(runner: Runner, args: Sequence[str], key: str) -> list[dict]:
    try:
        response = runner(args)
    except AwsError as error:
        if error.code == "ClusterNotFoundException":
            return []
        raise
    # ECS reports lookup problems in the body of a successful call.
    for failure in response["failures"]:
        if failure["reason"] != "MISSING":
            raise AwsError(args, f"{failure['reason']} for {failure.get('arn')}")
    return response[key]


def _ecs_cluster(runner: Runner, arn: str, rid: str) -> bool:
    found = _ecs_entries(runner, ["ecs", "describe-clusters", "--clusters", arn], "clusters")
    return any(cluster["status"] != "INACTIVE" for cluster in found)


def _ecs_in_cluster(rid: str) -> list[str]:
    # `<cluster>/<name>`; the older ARN format has no cluster (the default one).
    cluster, slash, _ = rid.partition("/")
    return ["--cluster", cluster] if slash else []


def _ecs_service(runner: Runner, arn: str, rid: str) -> bool:
    args = ["ecs", "describe-services", *_ecs_in_cluster(rid), "--services", arn]
    return any(s["status"] != "INACTIVE" for s in _ecs_entries(runner, args, "services"))


def _ecs_task(runner: Runner, arn: str, rid: str) -> bool:
    args = ["ecs", "describe-tasks", *_ecs_in_cluster(rid), "--tasks", arn]
    return any(t["lastStatus"] != "STOPPED" for t in _ecs_entries(runner, args, "tasks"))


def _ecs_task_definition(runner: Runner, arn: str, rid: str) -> bool:
    try:
        found = runner(["ecs", "describe-task-definition", "--task-definition", arn])
    except AwsError as error:
        # ClientException is generic, so the message has to match too.
        if error.code == "ClientException" and "Unable to describe task definition" in error.message:
            return False
        raise
    return found["taskDefinition"]["status"] == "ACTIVE"


def _load_balancer(runner: Runner, arn: str, rid: str) -> bool:
    if "/" in rid:  # `app/<name>/<id>`; a classic ARN ends in the name alone
        args = ["elbv2", "describe-load-balancers", "--load-balancer-arns", arn]
        return _lookup(runner, args, "LoadBalancers", "LoadBalancerNotFound")
    args = ["elb", "describe-load-balancers", "--load-balancer-names", rid]
    return _lookup(runner, args, "LoadBalancerDescriptions", "LoadBalancerNotFound")


def _log_group(runner: Runner, arn: str, rid: str) -> bool:
    found = runner(["logs", "describe-log-groups", "--log-group-name-prefix", rid])
    return any(group["logGroupName"] == rid for group in found["logGroups"])


def _ssm_parameter(runner: Runner, arn: str, rid: str) -> bool:
    # The ARN drops a hierarchical name's leading slash, so ask for both forms.
    args = ["ssm", "describe-parameters", "--parameter-filters", f"Key=Name,Values={rid},/{rid}"]
    return _lookup(runner, args, "Parameters")


# FIS never deletes an experiment: finished runs stay listed (and tagged) as history
# and cost nothing. Only a run still injecting faults counts as left behind.
FIS_ACTIVE_STATES = frozenset({"pending", "initiating", "running", "stopping"})


def _fis_experiment(runner: Runner, arn: str, rid: str) -> bool:
    try:
        found = runner(["fis", "get-experiment", "--id", rid])
    except AwsError as error:
        if error.code == "ResourceNotFoundException":
            return False
        raise
    return found["experiment"]["state"]["status"] in FIS_ACTIVE_STATES


VERIFIERS: dict[tuple[str, str], Verifier] = {
    ("ec2", "vpc"): _ec2("describe-vpcs", "vpc-id", "Vpcs"),
    ("ec2", "subnet"): _ec2("describe-subnets", "subnet-id", "Subnets"),
    ("ec2", "security-group"): _ec2("describe-security-groups", "group-id", "SecurityGroups"),
    ("ec2", "route-table"): _ec2("describe-route-tables", "route-table-id", "RouteTables"),
    ("ec2", "internet-gateway"): _ec2("describe-internet-gateways", "internet-gateway-id", "InternetGateways"),
    ("ec2", "network-interface"): _ec2("describe-network-interfaces", "network-interface-id", "NetworkInterfaces"),
    ("ec2", "elastic-ip"): _ec2("describe-addresses", "allocation-id", "Addresses"),
    ("ec2", "natgateway"): _nat_gateway,
    ("ecs", "cluster"): _ecs_cluster,
    ("ecs", "service"): _ecs_service,
    ("ecs", "task"): _ecs_task,
    ("ecs", "task-definition"): _ecs_task_definition,
    ("ecr", "repository"): _named(
        "ecr describe-repositories",
        "--repository-names",
        "repositories",
        "RepositoryNotFoundException",
    ),
    ("elasticloadbalancing", "loadbalancer"): _load_balancer,
    ("elasticloadbalancing", "targetgroup"): _by_arn(
        "elbv2 describe-target-groups",
        "--target-group-arns",
        "TargetGroups",
        "TargetGroupNotFound",
    ),
    ("elasticloadbalancing", "listener"): _by_arn(
        "elbv2 describe-listeners", "--listener-arns", "Listeners", "ListenerNotFound"
    ),
    ("rds", "db"): _named(
        "rds describe-db-instances",
        "--db-instance-identifier",
        "DBInstances",
        "DBInstanceNotFound",
    ),
    ("rds", "subgrp"): _named(
        "rds describe-db-subnet-groups",
        "--db-subnet-group-name",
        "DBSubnetGroups",
        "DBSubnetGroupNotFoundFault",
    ),
    ("rds", "snapshot"): _named(
        "rds describe-db-snapshots",
        "--db-snapshot-identifier",
        "DBSnapshots",
        "DBSnapshotNotFound",
    ),
    ("rds", "cluster-snapshot"): _named(
        "rds describe-db-cluster-snapshots",
        "--db-cluster-snapshot-identifier",
        "DBClusterSnapshots",
        "DBClusterSnapshotNotFoundFault",
    ),
    ("elasticache", "cluster"): _named(
        "elasticache describe-cache-clusters",
        "--cache-cluster-id",
        "CacheClusters",
        "CacheClusterNotFound",
    ),
    ("elasticache", "subnetgroup"): _named(
        "elasticache describe-cache-subnet-groups",
        "--cache-subnet-group-name",
        "CacheSubnetGroups",
        "CacheSubnetGroupNotFoundFault",
    ),
    ("elasticache", "snapshot"): _named(
        "elasticache describe-snapshots", "--snapshot-name", "Snapshots", "SnapshotNotFoundFault"
    ),
    ("logs", "log-group"): _log_group,
    ("servicediscovery", "namespace"): _named(
        "servicediscovery get-namespace", "--id", "Namespace", "NamespaceNotFound"
    ),
    ("servicediscovery", "service"): _named("servicediscovery get-service", "--id", "Service", "ServiceNotFound"),
    ("ssm", "parameter"): _ssm_parameter,
    ("iam", "policy"): _by_arn("iam get-policy", "--policy-arn", "Policy", "NoSuchEntity"),
    ("fis", "experiment-template"): _named(
        "fis get-experiment-template", "--id", "experimentTemplate", "ResourceNotFoundException"
    ),
    ("fis", "experiment"): _fis_experiment,
}


def _key(arn: str) -> str:
    """`service:resource`, the part of an ARN the sweep can also build."""
    parts = arn.split(":", 5)
    return f"{parts[2]}:{parts[5].removesuffix(':*')}"


def tagged_leftovers(runner: Runner) -> dict[str, str]:
    """Demo-tagged resources that still exist, or that nothing here can verify."""
    response = runner(["resourcegroupstaggingapi", "get-resources", "--tag-filters", f"Key={DEMO_TAG}"])
    found = {}
    for mapping in response["ResourceTagMappingList"]:
        if BOOTSTRAP_TAG in mapping["Tags"]:
            continue
        arn = mapping["ResourceARN"]
        key = _key(arn)
        service, resource = key.split(":", 1)
        kind, rid = [*re.split(r"[:/]", resource, maxsplit=1), ""][:2]
        verifier = VERIFIERS.get((service, kind))
        if verifier is None:
            found[key] = f"{arn} (unverified: no check for this type)"
        elif verifier(runner, arn, rid):
            found[key] = arn
    return found


# --- Sweep: billable types, tagged or not ---------------------------------------


def _load_balancer_tags(runner: Runner, service: str, option: str, ids: list[str]) -> list[dict]:
    descriptions = []
    for start in range(0, len(ids), TAG_BATCH):
        args = [service, "describe-tags", option, *ids[start : start + TAG_BATCH]]
        descriptions += runner(args)["TagDescriptions"]
    return descriptions


def swept_leftovers(runner: Runner) -> dict[str, str]:
    found: dict[str, str] = {}

    def add(key: str, label: str, tags: list[dict]) -> None:
        if BOOTSTRAP_TAG not in tags:
            found[key] = label

    for eni in runner(["ec2", "describe-network-interfaces"])["NetworkInterfaces"]:
        key = f"ec2:network-interface/{eni['NetworkInterfaceId']}"
        add(key, key, eni.get("TagSet", []))
    for address in runner(["ec2", "describe-addresses"])["Addresses"]:
        # EC2-Classic addresses had no allocation id.
        key = f"ec2:elastic-ip/{address.get('AllocationId') or address['PublicIp']}"
        add(key, key, address.get("Tags", []))
    for gateway in runner(["ec2", "describe-nat-gateways"])["NatGateways"]:
        if gateway["State"] != "deleted":
            key = f"ec2:natgateway/{gateway['NatGatewayId']}"
            add(key, key, gateway.get("Tags", []))
    for snapshot in runner(["rds", "describe-db-snapshots"])["DBSnapshots"]:
        arn = snapshot["DBSnapshotArn"]
        add(_key(arn), arn, snapshot.get("TagList", []))
    for snapshot in runner(["rds", "describe-db-cluster-snapshots"])["DBClusterSnapshots"]:
        arn = snapshot["DBClusterSnapshotArn"]
        add(_key(arn), arn, snapshot.get("TagList", []))
    # `describe-snapshots` omits serverless caches' snapshots.
    serverless = runner(["elasticache", "describe-serverless-cache-snapshots"])
    for snapshot in [
        *runner(["elasticache", "describe-snapshots"])["Snapshots"],
        *serverless["ServerlessCacheSnapshots"],
    ]:
        arn = snapshot["ARN"]
        tags = runner(["elasticache", "list-tags-for-resource", "--resource-name", arn])
        add(_key(arn), arn, tags["TagList"])

    arns = [balancer["LoadBalancerArn"] for balancer in runner(["elbv2", "describe-load-balancers"])["LoadBalancers"]]
    for description in _load_balancer_tags(runner, "elbv2", "--resource-arns", arns):
        arn = description["ResourceArn"]
        add(_key(arn), arn, description["Tags"])
    names = [
        balancer["LoadBalancerName"]
        for balancer in runner(["elb", "describe-load-balancers"])["LoadBalancerDescriptions"]
    ]
    for description in _load_balancer_tags(runner, "elb", "--load-balancer-names", names):
        key = f"elasticloadbalancing:loadbalancer/{description['LoadBalancerName']}"
        add(key, key, description["Tags"])
    return found


def find_leftovers(runner: Runner) -> list[str]:
    # Tagged labels win, so a resource both sources see is listed once, by ARN.
    return sorted({**swept_leftovers(runner), **tagged_leftovers(runner)}.values())


def main(runner: Runner = aws_cli) -> int:
    try:
        leftovers = find_leftovers(runner)
    except AwsError as error:
        print(f"Teardown check could not finish, so do not assume it is clean.\n{error}", file=sys.stderr)
        return 2
    if not leftovers:
        print(f"Teardown check: clean. Nothing left in {REGION}.")
        return 0
    print(f"Teardown check: {len(leftovers)} still in {REGION}:")
    for leftover in leftovers:
        print(f"  {leftover}")
    print("Some may still be deleting; rerun with `make teardown-check`.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
