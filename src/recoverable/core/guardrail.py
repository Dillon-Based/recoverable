"""Demo-tag guardrail (R-002): pure decision over the tags already read."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

DEMO_TAG = "recoverable:demo"
DEMO_TAG_VALUE = "true"


@dataclass(frozen=True)
class GuardrailDecision:
    allowed: bool
    reasons: tuple[str, ...]


def guardrail_decision(
    requested: Sequence[str],
    target: str,
    tags_by_resource: Mapping[str, Mapping[str, str]],
) -> GuardrailDecision:
    """Allow only one requested Component, with the Component and every resource demo-tagged.

    `tags_by_resource` holds the target (by Component id) and each mechanism resource.
    A resource with no entry counts as untagged. Every failing reason is returned.
    """
    reasons: list[str] = []
    if len(requested) != 1:
        reasons.append(f"exactly one Component per Experiment, got {len(requested)}: {list(requested)}")
    elif requested[0] != target:
        reasons.append(f"requested Component {requested[0]!r} is not the target {target!r}")
    for resource, tags in tags_by_resource.items():
        if tags.get(DEMO_TAG) != DEMO_TAG_VALUE:
            reasons.append(f"{resource!r} is not tagged {DEMO_TAG}={DEMO_TAG_VALUE}")
    if target not in tags_by_resource:
        reasons.append(f"{target!r} has no tags read")
    return GuardrailDecision(allowed=not reasons, reasons=tuple(reasons))
