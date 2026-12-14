"""The shipped Policies folder, and copies of it with one Policy's severity changed."""

from __future__ import annotations

import shutil
from pathlib import Path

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
