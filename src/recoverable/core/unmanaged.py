"""Unmanaged Resources: live resources with no counterpart in Terraform state, less the exclusion list (R4)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from recoverable.core.model.graph import UnmanagedResource

_NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
_REVISION = re.compile(r":\d+$")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class LiveResource(_Frozen):
    """One resource of the Resource Explorer index."""

    arn: _NonEmptyStr
    type: _NonEmptyStr
    tags: dict[str, str] = {}


class Tag(_Frozen):
    key: _NonEmptyStr
    value: str | None = None  # None: any value


class Exclusion(_Frozen):
    """One line of the exclusion list. Every field it names must match."""

    reason: _NonEmptyStr
    type: _NonEmptyStr | None = None
    resource: _NonEmptyStr | None = None  # full match on the ARN's resource part
    tag: Tag | None = None

    @model_validator(mode="after")
    def _names_a_matcher(self) -> Self:
        if self.type is None and self.resource is None and self.tag is None:
            raise ValueError("needs at least one of type, resource and tag")
        if self.resource is not None:
            try:
                re.compile(self.resource)
            except re.error as exc:
                raise ValueError(f"resource is not a regular expression: {exc}") from None
        return self

    def matches(self, live: LiveResource) -> bool:
        if self.type is not None and live.type != self.type:
            return False
        if self.resource is not None and not re.fullmatch(self.resource, resource_part(live.arn)):
            return False
        if self.tag is not None:
            value = live.tags.get(self.tag.key)
            if value is None or (self.tag.value is not None and value != self.tag.value):
                return False
        return True


def resource_part(arn: str) -> str:
    """Everything after the account id: no account id reaches a committed file."""
    parts = arn.split(":", 5)
    return parts[5] if len(parts) == 6 else arn


def _normal(arn: str) -> str:
    # A task definition's revision changes on every deploy; state holds only the latest.
    return _REVISION.sub("", arn) if ":task-definition/" in arn else arn


def find_unmanaged(
    live: Iterable[LiveResource],
    managed_arns: Iterable[str],
    managed_ids: Iterable[str],
    exclusions: Iterable[Exclusion],
    exists: Callable[[LiveResource], bool] = lambda _: True,
) -> tuple[UnmanagedResource, ...]:
    """The live resources that are not managed and match no exclusion, sorted by (type, id), once each.

    `exists` is asked only about those: the index can list a deleted resource for a day or more.
    """
    arns = {_normal(arn) for arn in managed_arns}
    ids = set(managed_ids)
    rules = tuple(exclusions)
    found = {
        (item.type, resource_part(item.arn))
        for item in live
        if _normal(item.arn) not in arns
        and resource_part(item.arn).rsplit("/", 1)[-1] not in ids
        and not any(rule.matches(item) for rule in rules)
        and exists(item)
    }
    return tuple(UnmanagedResource(id=name, type=kind) for kind, name in sorted(found))
