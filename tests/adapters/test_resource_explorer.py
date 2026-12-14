"""`adapters.resource_explorer`: live resources from a fake client or a saved listing. No test reaches AWS."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, NoCredentialsError

from recoverable.adapters.resource_explorer import ResourceExplorerError, list_live, read_listing
from recoverable.core.unmanaged import LiveResource


class _Client:
    def __init__(self, pages: list[dict[str, Any]], error: Exception | None = None) -> None:
        self.pages, self.error, self.query = pages, error, None

    def get_paginator(self, name: str) -> Any:
        assert name == "search"
        return self

    def paginate(self, **kwargs: Any) -> Any:
        self.query = kwargs
        if self.error:
            raise self.error
        return iter(self.pages)


def _item(name: str, tags: list[dict[str, str]] | None = None) -> dict[str, Any]:
    properties = [] if tags is None else [{"Name": "tags", "Data": tags}]
    return {"Arn": f"arn:aws:sqs:us-east-1:123456789012:{name}", "ResourceType": "sqs:queue", "Properties": properties}


@pytest.mark.p1
def test_every_page_is_read_with_its_tags() -> None:
    client = _Client([{"Resources": [_item("a", [{"Key": "k", "Value": "v"}])]}, {"Resources": [_item("b")]}, {}])

    live = list_live(client)

    assert client.query == {"QueryString": "*"}
    assert live == (
        LiveResource(arn="arn:aws:sqs:us-east-1:123456789012:a", type="sqs:queue", tags={"k": "v"}),
        LiveResource(arn="arn:aws:sqs:us-east-1:123456789012:b", type="sqs:queue", tags={}),
    )


@pytest.mark.p1
@pytest.mark.parametrize(
    "error",
    [NoCredentialsError(), ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "Search")],
    ids=["no-credentials", "denied"],
)
def test_a_failed_search_is_a_resource_explorer_error(error: Exception) -> None:
    with pytest.raises(ResourceExplorerError):
        list_live(_Client([], error))


@pytest.mark.p1
def test_a_response_without_an_arn_is_a_resource_explorer_error() -> None:
    with pytest.raises(ResourceExplorerError, match="unexpected"):
        list_live(_Client([{"Resources": [{"ResourceType": "sqs:queue"}]}]))


@pytest.mark.p1
def test_a_saved_listing_is_read_and_a_bad_one_is_refused(tmp_path: Path) -> None:
    good = tmp_path / "good.json"
    good.write_text('[{"arn": "arn:aws:sqs:us-east-1:1:q", "type": "sqs:queue"}]', encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text('{"arn": 1}', encoding="utf-8")

    assert read_listing(good)[0].tags == {}
    with pytest.raises(ResourceExplorerError):
        read_listing(bad)
    with pytest.raises(FileNotFoundError):
        read_listing(tmp_path / "absent.json")


@pytest.mark.p1
def test_a_search_that_hit_the_1000_result_cap_is_refused() -> None:
    page = {"Resources": [_item("a")], "Count": {"TotalResources": 1000, "Complete": False}}

    with pytest.raises(ResourceExplorerError, match="1,000"):
        list_live(_Client([page]))


class _Aws:
    """A boto3 client whose calls succeed, or raise `error`; remembers what it was asked."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error, self.calls = error, []

    def __getattr__(self, name: str) -> Any:
        def call(**kwargs: Any) -> dict[str, Any]:
            self.calls.append((name, kwargs))
            if self.error:
                raise self.error
            return {}

        return call


def _gone(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "m"}}, "Op")


@pytest.mark.p1
@pytest.mark.parametrize(
    ("kind", "arn", "service", "call"),
    [
        ("iam:role", "arn:aws:iam::1:role/path/app", "iam", ("get_role", {"RoleName": "app"})),
        ("iam:policy", "arn:aws:iam::1:policy/p", "iam", ("get_policy", {"PolicyArn": "arn:aws:iam::1:policy/p"})),
        (
            "ec2:elastic-ip",
            "arn:aws:ec2:us-east-1:1:elastic-ip/eipalloc-1",
            "ec2",
            ("describe_addresses", {"AllocationIds": ["eipalloc-1"]}),
        ),
        (
            "ec2:internet-gateway",
            "arn:aws:ec2:us-east-1:1:internet-gateway/igw-1",
            "ec2",
            ("describe_internet_gateways", {"InternetGatewayIds": ["igw-1"]}),
        ),
        (
            "ec2:subnet",
            "arn:aws:ec2:us-east-1:1:subnet/subnet-1",
            "ec2",
            ("describe_subnets", {"SubnetIds": ["subnet-1"]}),
        ),
    ],
)
def test_a_deleted_iam_or_elastic_ip_resource_is_reported_gone(kind: str, arn: str, service: str, call: tuple) -> None:
    from recoverable.adapters.resource_explorer import resource_exists

    item = LiveResource(arn=arn, type=kind)
    present, missing = (
        _Aws(),
        _Aws(
            _gone(
                {
                    "iam:role": "NoSuchEntity",
                    "iam:policy": "NoSuchEntity",
                    "ec2:internet-gateway": "InvalidInternetGatewayID.NotFound",
                    "ec2:subnet": "InvalidSubnetID.NotFound",
                }.get(kind, "InvalidAllocationID.NotFound")
            )
        ),
    )

    assert resource_exists(item, {service: present}) is True
    assert present.calls == [call]
    assert resource_exists(item, {service: missing}) is False


@pytest.mark.p1
def test_other_types_keep_the_indexs_word_and_other_errors_fail() -> None:
    from recoverable.adapters.resource_explorer import resource_exists

    queue = LiveResource(arn="arn:aws:sqs:us-east-1:1:q", type="sqs:queue")
    role = LiveResource(arn="arn:aws:iam::1:role/r", type="iam:role")

    assert resource_exists(queue, {}) is True
    with pytest.raises(ResourceExplorerError):
        resource_exists(role, {"iam": _Aws(_gone("AccessDenied"))})
    with pytest.raises(ResourceExplorerError):
        resource_exists(role, {"iam": _Aws(NoCredentialsError())})
