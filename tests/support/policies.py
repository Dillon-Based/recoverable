"""The shipped Policies folder, and copies of it with one Policy's severity changed or the tier Policy changed."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import yaml

POLICIES = Path(__file__).resolve().parents[2] / "policies"


def promoted_policies(tmp_path: Path) -> Path:
    """A copy of `policies/` with Policy (d)'s one severity line changed to gating."""
    copy = tmp_path / "policies"
    shutil.copytree(POLICIES, copy)
    path = copy / "demo_tag.rego"
    text = path.read_text(encoding="utf-8")
    if text.count('severity := "advisory"') != 1:
        raise ValueError("demo_tag.rego no longer has exactly one advisory severity line")
    path.write_text(text.replace('severity := "advisory"', 'severity := "gating"'), encoding="utf-8")
    return copy


TIER_FILES = ("change-risk-tier.yaml", "change_risk_tier.rego", "change_risk_tier_test.rego")


def _copy(tmp_path: Path, name: str) -> Path:
    copy = tmp_path / name
    shutil.copytree(POLICIES, copy)
    return copy


def policies_before_the_tier(tmp_path: Path) -> Path:
    """A copy of `policies/` as a base from before this story: no tier data and no tier Policy."""
    copy = _copy(tmp_path, "old-policies")
    for name in TIER_FILES:
        (copy / name).unlink()
    return copy


def policies_without_the_tier_policy(tmp_path: Path) -> Path:
    """A broken copy of `policies/`: the tier data, but no tier Policy, so 0 tier results."""
    copy = _copy(tmp_path, "no-tier-policy")
    (copy / "change_risk_tier.rego").unlink()
    (copy / "change_risk_tier_test.rego").unlink()
    return copy


def policies_with_two_tier_policies(tmp_path: Path) -> Path:
    """A broken copy of `policies/`: the tier Policy twice, in two packages, so 2 tier results."""
    copy = _copy(tmp_path, "two-tier-policies")
    text = (copy / "change_risk_tier.rego").read_text(encoding="utf-8")
    twin = text.replace("package recoverable.change_risk_tier", "package recoverable.change_risk_tier_twin")
    (copy / "change_risk_tier_twin.rego").write_text(twin, encoding="utf-8")
    return copy


def policies_with_tier_data(tmp_path: Path, edit: Callable[[dict], object]) -> Path:
    """A copy of `policies/` whose tier data `edit` changed in place; the Rego is the shipped one."""
    copy = _copy(tmp_path, "edited-tier-data")
    path = copy / "change-risk-tier.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return copy
