"""The committed exclusion list: every line is valid, has a reason, and is covered by a fixture."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from recoverable.adapters.exclusions import ExclusionError, load_exclusions
from recoverable.adapters.resource_explorer import read_listing
from recoverable.core.unmanaged import LiveResource, find_unmanaged

ROOT = Path(__file__).resolve().parents[2]
COMMITTED = ROOT / "unmanaged-exclusions.yaml"
SAMPLE = ROOT / "tests/fixtures/discovery/live-resources.json"


@pytest.mark.p0
@pytest.mark.covers("3.5:AC-1")
def test_the_sample_listing_leaves_nothing_unmanaged() -> None:
    assert find_unmanaged(read_listing(SAMPLE), [], [], load_exclusions(COMMITTED)) == ()


@pytest.mark.p0
def test_every_exclusion_line_drops_a_resource_of_the_sample() -> None:
    sample = read_listing(SAMPLE)
    loaded = load_exclusions(COMMITTED)
    # Read the reasons straight from the YAML, so a loader that drops lines fails here.
    committed = [entry["reason"] for entry in yaml.safe_load(COMMITTED.read_text())["exclusions"]]
    assert [line.reason for line in loaded] == committed
    assert committed, "the committed exclusion list is empty"
    for line in loaded:
        assert any(line.matches(item) for item in sample), f"no fixture resource for: {line.reason}"


@pytest.mark.p0
@pytest.mark.parametrize(
    "hand_made",
    [
        LiveResource(arn="arn:aws:sqs:us-east-1:123456789012:recoverable-console-check", type="sqs:queue"),
        LiveResource(arn="arn:aws:ec2:us-east-1:123456789012:vpc/vpc-0000000000000000", type="ec2:vpc"),
        LiveResource(arn="arn:aws:iam::123456789012:role/recoverable-hand-made", type="iam:role"),
        LiveResource(arn="arn:aws:ec2:us-east-1:123456789012:subnet/subnet-0d0897dc74dc19df70", type="ec2:subnet"),
    ],
    ids=["queue", "other-vpc", "other-role", "near-miss-subnet"],
)
def test_a_hand_made_resource_is_not_excluded(hand_made: LiveResource) -> None:
    assert len(find_unmanaged([hand_made], [], [], load_exclusions(COMMITTED))) == 1


@pytest.mark.p1
@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("exclusions: [{type: x}]", r"exclusions\[1\]\.reason"),
        ("exclusions: [{reason: r}]", "at least one of"),
        ("exclusions: [{reason: r, resource: '('}]", "regular expression"),
        ("exclusions: [{reason: r, type: x, extra: 1}]", "extra"),
        ("other: []", "`exclusions`"),
        ("exclusions: [", "not YAML"),
    ],
    ids=["no-reason", "no-matcher", "bad-regex", "unknown-key", "wrong-shape", "bad-yaml"],
)
def test_a_bad_file_names_the_line(tmp_path: Path, content: str, problem: str) -> None:
    path = tmp_path / "e.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ExclusionError, match=problem):
        load_exclusions(path)


def _near(arn_tail: str, kind: str, tags: dict[str, str] | None = None, service: str = "x") -> LiveResource:
    return LiveResource(arn=f"arn:aws:{service}:us-east-1:000000000000:{arn_tail}", type=kind, tags=tags or {})


# For each line, in file order: a resource it must keep listed (same kind, a different name or missing field).
_NEAR_MISSES = [
    _near("budget/other", "budgets:budget", {"recoverable:layer": "other"}),
    _near("role/recoverable-hand-made", "iam:role"),
    _near("bucket", "s3:bucket", {"projects": "x"}),
    _near("role/ticketscope-hand-made", "iam:role"),
    _near("security-group/sg-1", "ec2:security-group"),
    _near("vpc-block-public-access-options", "ec2:vpc"),
    _near("elastic-ip/eipalloc-1", "ec2:vpc-endpoint"),
    _near("vpc/vpc-1", "ec2:vpc"),
    _near("managed-instance/mi-1", "ssm:managed-instance", {"OTHER": "x"}),
    _near("experiment-template/EXT1", "fis:experiment-template"),
    _near("role/hand-made", "iam:role"),
    _near("role/managed/Hand", "iam:role"),
    _near("policy/Hand", "iam:policy"),
    _near("alias/hand-made", "kms:alias"),
    _near("organization/o-handmade00", "organizations:organization"),
    _near("vpc/vpc-0d001bce5c1310d0a0", "ec2:vpc"),
    _near("subnet/subnet-0d0897dc74dc19df7a", "ec2:subnet"),
    _near("workgroup/hand-made", "athena:workgroup"),
    _near("parametergroup/default.hand-made", "memorydb:parametergroup"),
    _near("budget/mine", "budgets:budget"),
    _near("hostedzone/Z0HANDMADE", "route53:hostedzone"),
]


@pytest.mark.p0
def test_every_exclusion_line_keeps_its_near_miss_listed() -> None:
    lines = load_exclusions(COMMITTED)
    assert len(lines) == len(_NEAR_MISSES), "one near miss per exclusion line, in file order"
    for line, miss in zip(lines, _NEAR_MISSES, strict=True):
        assert not line.matches(miss), f"{line.reason} swallows {miss.arn}"
