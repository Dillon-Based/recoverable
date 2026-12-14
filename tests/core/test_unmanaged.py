"""`core.unmanaged`: which live resources are Unmanaged Resources."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from recoverable.core.model.graph import UnmanagedResource
from recoverable.core.unmanaged import Exclusion, LiveResource, Tag, find_unmanaged, resource_part

ACCOUNT = "123456789012"


def _live(
    resource: str, kind: str = "sqs:queue", tags: dict[str, str] | None = None, service: str = "sqs"
) -> LiveResource:
    return LiveResource(arn=f"arn:aws:{service}:us-east-1:{ACCOUNT}:{resource}", type=kind, tags=tags or {})


@pytest.mark.p1
def test_a_resource_with_no_counterpart_in_state_is_listed_without_the_account_id() -> None:
    found = find_unmanaged([_live("hand-made")], [], [], [])

    assert found == (UnmanagedResource(id="hand-made", type="sqs:queue"),)
    assert ACCOUNT not in found[0].id


@pytest.mark.p1
def test_managed_and_excluded_resources_are_not_listed() -> None:
    managed = _live("kept")
    excluded = _live("noise", tags={"project": "x"})
    rule = Exclusion(reason="another project", tag=Tag(key="project"))

    assert find_unmanaged([managed, excluded], [managed.arn], [], [rule]) == ()


@pytest.mark.p1
def test_ids_aws_made_for_a_managed_resource_are_not_listed() -> None:
    sg = _live("security-group/sg-0abc", "ec2:security-group", service="ec2")

    assert find_unmanaged([sg], [], ["sg-0abc"], []) == ()
    assert find_unmanaged([sg], [], ["sg-0other"], []) != ()


@pytest.mark.p1
def test_a_task_definition_revision_does_not_make_it_unmanaged() -> None:
    live = _live("task-definition/api:7", "ecs:task-definition", service="ecs")

    assert find_unmanaged([live], [live.arn.replace(":7", ":8")], [], []) == ()


@pytest.mark.p1
def test_the_list_is_sorted_and_has_no_repeats() -> None:
    found = find_unmanaged([_live("b"), _live("a"), _live("b"), _live("c", "sns:topic", service="sns")], [], [], [])

    assert [(r.type, r.id) for r in found] == [("sns:topic", "c"), ("sqs:queue", "a"), ("sqs:queue", "b")]


@pytest.mark.p1
def test_every_field_an_exclusion_names_must_match() -> None:
    rule = Exclusion(reason="r", type="sqs:queue", resource="team-.*", tag=Tag(key="k", value="v"))

    assert rule.matches(_live("team-a", tags={"k": "v"}))
    assert not rule.matches(_live("team-a", tags={"k": "other"}))
    assert not rule.matches(_live("team-a"))
    assert not rule.matches(_live("other", tags={"k": "v"}))
    assert not rule.matches(_live("team-a", "sns:topic", {"k": "v"}))
    assert not rule.matches(_live("xteam-a", tags={"k": "v"}))  # a full match, not a search


@pytest.mark.p1
@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"type": "x"},
        {"reason": "r"},
        {"reason": "", "type": "x"},
        {"reason": "r", "resource": "("},
        {"reason": "r", "type": "x", "extra": 1},
    ],
    ids=["empty", "no-reason", "no-matcher", "blank-reason", "bad-regex", "unknown-key"],
)
def test_an_unusable_exclusion_is_refused(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Exclusion.model_validate(fields)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("arn", "part"),
    [
        (f"arn:aws:sqs:us-east-1:{ACCOUNT}:q", "q"),
        (f"arn:aws:iam::{ACCOUNT}:role/a/b", "role/a/b"),
        ("arn:aws:s3:::bucket", "bucket"),
        ("odd", "odd"),
    ],
)
def test_the_resource_part_is_what_follows_the_account_id(arn: str, part: str) -> None:
    assert resource_part(arn) == part


@pytest.mark.p1
@pytest.mark.covers("3.5:AC-2")
def test_a_resource_that_no_longer_exists_is_not_listed_and_only_survivors_are_asked() -> None:
    asked: list[str] = []

    def exists(item: LiveResource) -> bool:
        asked.append(item.arn)
        return "gone" not in item.arn

    managed = _live("kept")
    found = find_unmanaged([_live("gone"), _live("here"), managed], [managed.arn], [], [], exists)

    assert [r.id for r in found] == ["here"]
    assert len(asked) == 2 and managed.arn not in asked
