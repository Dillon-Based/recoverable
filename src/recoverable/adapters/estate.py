"""The deployed estate as AWS reports it: the API address and the tags of what an Experiment touches."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from recoverable.core.guardrail import DEMO_TAG, DEMO_TAG_VALUE

LOAD_BALANCER = "recoverable-demo"
COMPONENT_TAG = "recoverable:component"
EXPERIMENT_TAG = "recoverable:experiment"


class EstateError(Exception):
    """AWS did not give a usable answer about the estate."""


def _aws_errors() -> tuple[type[Exception], ...]:
    from botocore.exceptions import BotoCoreError, ClientError

    return (BotoCoreError, ClientError)


def api_origin(elbv2: Any) -> str:
    """`http://<DNS name>` of the load balancer named `recoverable-demo`."""
    try:
        found = elbv2.describe_load_balancers(Names=[LOAD_BALANCER])["LoadBalancers"]
    except _aws_errors() as exc:
        raise EstateError(f"load balancer {LOAD_BALANCER!r}: {exc}") from None
    except (KeyError, TypeError) as exc:
        raise EstateError(f"load balancer {LOAD_BALANCER!r}: unexpected response {exc!r}") from None
    if len(found) != 1 or not found[0].get("DNSName"):
        raise EstateError(f"expected one load balancer named {LOAD_BALANCER!r}, found {len(found)}")
    return f"http://{found[0]['DNSName']}"


def _tag_map(entries: Any) -> dict[str, str]:
    return {entry["Key"]: entry["Value"] for entry in entries or ()}


def find_template(fis: Any, experiment: str) -> str:
    """The id of the one FIS template tagged for the demo and `experiment`; EstateError otherwise."""
    wanted = {DEMO_TAG: DEMO_TAG_VALUE, EXPERIMENT_TAG: experiment}
    return _template(fis, experiment, wanted)[0]


def _templates(fis: Any, experiment: str) -> list[tuple[str, dict[str, str]]]:
    found: list[tuple[str, dict[str, str]]] = []
    token: str | None = None
    try:
        while True:
            page = fis.list_experiment_templates(**({"nextToken": token} if token else {}))
            for item in page.get("experimentTemplates", ()):
                tags = dict(item.get("tags") or {})
                if tags.get(EXPERIMENT_TAG) == experiment:
                    found.append((item["id"], tags))
            token = page.get("nextToken")
            if not token:
                return found
    except _aws_errors() as exc:
        raise EstateError(f"FIS templates: {exc}") from None


def _template(fis: Any, experiment: str, wanted: Mapping[str, str]) -> tuple[str, dict[str, str]]:
    matches = [
        (ident, tags)
        for ident, tags in _templates(fis, experiment)
        if all(tags.get(key) == value for key, value in wanted.items())
    ]
    if len(matches) != 1:
        raise EstateError(f"expected one FIS template tagged {dict(wanted)}, found {len(matches)}")
    return matches[0]


class AwsTagReader:
    """`TagReader` over AWS. A read that finds nothing returns no tags, so the guardrail refuses."""

    def __init__(self, tagging: Any, ssm: Any, fis: Any, sts: Any, region: str) -> None:
        self._tagging = tagging
        self._ssm = ssm
        self._fis = fis
        self._sts = sts
        self._region = region

    def read_tags(self, resource: str) -> Mapping[str, str]:
        try:
            if resource.startswith("/"):
                return self._parameter(resource)
            if resource.startswith("ecs:service/"):
                return self._by_arn(f"arn:aws:ecs:{self._region}:{self._account()}:{resource[4:]}")
            if resource.startswith("rds:db/"):
                name = resource.removeprefix("rds:db/")
                return self._by_arn(f"arn:aws:rds:{self._region}:{self._account()}:db:{name}")
            if resource.startswith("fis:experiment-template/"):
                return self._template(resource.removeprefix("fis:experiment-template/"))
            return self._component(resource)
        except _aws_errors() as exc:
            raise EstateError(f"cannot read tags of {resource!r}: {exc}") from None

    def _account(self) -> str:
        return self._sts.get_caller_identity()["Account"]

    def _parameter(self, name: str) -> dict[str, str]:
        from botocore.exceptions import ClientError

        try:
            response = self._ssm.list_tags_for_resource(ResourceType="Parameter", ResourceId=name)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "InvalidResourceId":
                return {}
            raise
        return _tag_map(response.get("TagList"))

    def _by_arn(self, arn: str) -> dict[str, str]:
        mappings = self._tagging.get_resources(ResourceARNList=[arn]).get("ResourceTagMappingList", ())
        if len(mappings) != 1 or mappings[0].get("ResourceARN", arn) != arn:
            return {}
        return _tag_map(mappings[0].get("Tags"))

    def _template(self, name: str) -> dict[str, str]:
        matches = _templates(self._fis, name)
        return matches[0][1] if len(matches) == 1 else {}

    def _component(self, component: str) -> dict[str, str]:
        """Demo-tagged only if every resource tagged with this Component is."""
        mappings: list[Any] = []
        token = ""
        while True:
            page = self._tagging.get_resources(
                TagFilters=[{"Key": COMPONENT_TAG, "Values": [component]}],
                **({"PaginationToken": token} if token else {}),
            )
            mappings.extend(page.get("ResourceTagMappingList", ()))
            token = page.get("PaginationToken") or ""
            if not token:
                break
        if not mappings:
            return {}
        if any(_tag_map(m.get("Tags")).get(DEMO_TAG) != DEMO_TAG_VALUE for m in mappings):
            return {COMPONENT_TAG: component}
        return {COMPONENT_TAG: component, DEMO_TAG: DEMO_TAG_VALUE}
