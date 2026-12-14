"""Whether a change has a Change Cost Forecast, and the Forecast (AD-3, AD-11).

Pure: it reads the policy input `core.policy_input` built and the one `change-risk-tier` result, and never re-scores
or re-derives either. Only `core.check` imports it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from recoverable.core.model.forecast import Forecast, Signal
from recoverable.core.policy_input import TierResult


def forecast(policy_input: Mapping[str, Any], tier: TierResult) -> Forecast | None:
    """The Forecast of the planned change, or None when no planned change touches a Component.

    A change to only `_platform` or untagged resources, or no change at all, has no forecast.
    """
    if not any(change["component"] is not None for change in policy_input["planned_changes"]):
        return None
    return Forecast.model_validate(
        {
            "change_risk_tier_version": tier.version,
            "tier": tier.tier,
            "signals": tuple(Signal.model_validate(signal) for signal in tier.signals),
        }
    )
