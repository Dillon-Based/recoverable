"""List live resources from the AWS Resource Explorer index, or from a saved listing (R4)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from recoverable.core.unmanaged import LiveResource

_REGION = "us-east-1"  # where the bootstrap layer keeps the index
_LISTING = TypeAdapter(list[LiveResource])


class ResourceExplorerError(ValueError):
    """The live resources cannot be listed in full."""


def list_live(client: Any = None) -> tuple[LiveResource, ...]:
    """Every resource of the default view; `client` is a boto3 `resource-explorer-2` client."""
    # Imported here so that other commands do not load the AWS SDK.
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    found: list[LiveResource] = []
    try:
        client = client or boto3.client("resource-explorer-2", region_name=_REGION)
        for page in client.get_paginator("search").paginate(QueryString="*"):
            # `Search` counts no more than 1,000 matches; a longer listing would silently miss resources.
            if page.get("Count", {}).get("Complete") is False:
                raise ResourceExplorerError("the index holds more resources than one Search returns (1,000)")
            for item in page.get("Resources", ()):
                tags = {
                    entry["Key"]: entry["Value"]
                    for prop in item.get("Properties", ())
                    if prop.get("Name") == "tags"
                    for entry in prop.get("Data", ())
                }
                found.append(LiveResource(arn=item["Arn"], type=item["ResourceType"], tags=tags))
    except (BotoCoreError, ClientError) as exc:
        raise ResourceExplorerError(str(exc)) from None
    except (KeyError, TypeError, ValidationError) as exc:
        raise ResourceExplorerError(f"unexpected Search response: {exc!r}") from None
    return tuple(found)


def read_listing(path: Path) -> tuple[LiveResource, ...]:
    """A saved listing: a JSON list of `{arn, type, tags}`. Raises OSError and ResourceExplorerError."""
    try:
        return tuple(_LISTING.validate_json(path.read_bytes()))
    except ValidationError as exc:
        raise ResourceExplorerError(f"not a list of {{arn, type, tags}}: {exc.errors()[0]['msg']}") from None


# The index lags deletions by up to 36 hours (AWS docs), and IAM and Elastic IPs are replaced on every deploy.
_NOT_FOUND = {
    "NoSuchEntity",
    "InvalidAllocationID.NotFound",
    "InvalidInternetGatewayID.NotFound",
    "InvalidSubnetID.NotFound",
}


def resource_exists(item: LiveResource, clients: dict[str, Any] | None = None) -> bool:
    """False only when AWS says `item` is gone. Types not checked here keep the index's word.

    `clients` maps `iam` and `ec2` to boto3 clients. Raises ResourceExplorerError on any other failure.
    """
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    clients = {} if clients is None else clients
    name = item.arn.rsplit("/", 1)[-1]

    def client(service: str) -> Any:
        if service not in clients:
            clients[service] = boto3.client(service, region_name=_REGION)
        return clients[service]

    try:
        if item.type == "iam:role":
            client("iam").get_role(RoleName=name)
        elif item.type == "iam:policy":
            client("iam").get_policy(PolicyArn=item.arn)
        elif item.type == "ec2:elastic-ip":
            client("ec2").describe_addresses(AllocationIds=[name])
        elif item.type == "ec2:internet-gateway":
            client("ec2").describe_internet_gateways(InternetGatewayIds=[name])
        elif item.type == "ec2:subnet":
            client("ec2").describe_subnets(SubnetIds=[name])
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in _NOT_FOUND:
            return False
        raise ResourceExplorerError(f"{item.arn}: {exc}") from None
    except BotoCoreError as exc:
        raise ResourceExplorerError(f"{item.arn}: {exc}") from None
    return True
