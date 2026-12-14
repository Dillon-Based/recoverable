"""API origin and tag reads on stubbed clients; reads that find nothing are untagged."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from recoverable.adapters.estate import AwsTagReader, EstateError, api_origin
from tests.builders import tagging_entry

pytestmark = pytest.mark.p1

DEMO = {"Key": "recoverable:demo", "Value": "true"}


class Elb:
    def __init__(self, found):
        self.found = found

    def describe_load_balancers(self, Names):
        assert Names == ["recoverable-demo"]
        return {"LoadBalancers": self.found}


def test_api_origin_is_the_dns_name():
    assert api_origin(Elb([{"DNSName": "lb.example.com"}])) == "http://lb.example.com"


def test_api_origin_fails_without_exactly_one():
    with pytest.raises(EstateError):
        api_origin(Elb([]))


class Tagging:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls: list[dict] = []

    def get_resources(self, **kw):
        self.calls.append(kw)
        return self.pages.pop(0)


class Ssm:
    def __init__(self, tags=None, error=None):
        self.tags, self.error, self.asked = tags, error, None

    def list_tags_for_resource(self, **kw):
        self.asked = kw
        if self.error:
            raise ClientError({"Error": {"Code": self.error}}, "ListTagsForResource")
        return {"TagList": self.tags}


class Fis:
    def __init__(self, templates):
        self.templates = templates

    def list_experiment_templates(self, **kw):
        return {"experimentTemplates": self.templates}


class Sts:
    def get_caller_identity(self):
        return {"Account": "123456789012"}


def _reader(tagging=None, ssm=None, fis=None):
    return AwsTagReader(tagging or Tagging([]), ssm or Ssm(), fis or Fis([]), Sts(), "us-east-1")


def test_parameter_tags():
    ssm = Ssm([DEMO])
    assert _reader(ssm=ssm).read_tags("/recoverable/card-network/mode") == {"recoverable:demo": "true"}
    assert ssm.asked == {"ResourceType": "Parameter", "ResourceId": "/recoverable/card-network/mode"}


def test_missing_parameter_reads_untagged():
    assert _reader(ssm=Ssm(error="InvalidResourceId")).read_tags("/nope") == {}


def test_other_aws_errors_are_raised():
    with pytest.raises(EstateError):
        _reader(ssm=Ssm(error="AccessDeniedException")).read_tags("/x")


@pytest.mark.parametrize(
    ("resource", "arn"),
    [
        (
            "ecs:service/recoverable-demo/recoverable-api",
            "arn:aws:ecs:us-east-1:123456789012:service/recoverable-demo/recoverable-api",
        ),
        ("rds:db/recoverable-postgres", "arn:aws:rds:us-east-1:123456789012:db:recoverable-postgres"),
    ],
)
def test_arn_resources(resource, arn):
    tagging = Tagging([{"ResourceTagMappingList": [tagging_entry(arn, (DEMO,))]}])
    assert _reader(tagging).read_tags(resource) == {"recoverable:demo": "true"}
    assert tagging.calls == [{"ResourceARNList": [arn]}]


def test_unmatched_arn_reads_untagged():
    assert _reader(Tagging([{"ResourceTagMappingList": []}])).read_tags("rds:db/x") == {}


def test_template_tags_need_exactly_one_match():
    one = [{"id": "T", "tags": {"recoverable:experiment": "api", "recoverable:demo": "true"}}]
    assert _reader(fis=Fis(one)).read_tags("fis:experiment-template/api")["recoverable:demo"] == "true"
    assert _reader(fis=Fis(one * 2)).read_tags("fis:experiment-template/api") == {}
    assert _reader(fis=Fis([])).read_tags("fis:experiment-template/api") == {}


def test_component_is_demo_only_if_every_resource_is():
    ok = tagging_entry("a", (DEMO,))
    bad = tagging_entry("b")
    paged = Tagging([{"ResourceTagMappingList": [ok], "PaginationToken": "t"}, {"ResourceTagMappingList": [ok]}])
    assert _reader(paged).read_tags("redis")["recoverable:demo"] == "true"
    assert paged.calls[0]["TagFilters"] == [{"Key": "recoverable:component", "Values": ["redis"]}]
    assert paged.calls[1]["PaginationToken"] == "t"
    assert "recoverable:demo" not in _reader(Tagging([{"ResourceTagMappingList": [ok, bad]}])).read_tags("redis")
    assert _reader(Tagging([{"ResourceTagMappingList": []}])).read_tags("redis") == {}
