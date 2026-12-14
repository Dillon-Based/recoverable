# The change-risk-tier Policy: the Change Risk Tier of the planned change and the signals that set it (AD-11).
# Planned changes come from core.policy_input; the tier data (stateful types) comes from the base `policies/`
# through the input, so a pull request cannot loosen its own tier. Rego compares and never walks edges.
# It reports through `deny`, because Conftest queries only `deny`, `violation` and `warn`; adapters.conftest takes
# the result out before reading Policy Findings, so it never gates.
package recoverable.change_risk_tier

import rego.v1

policy_id := "change-risk-tier"

version := "1.0.0"

_stateful_types := {t | some t in input.change_risk_tier.stateful_types}

_on(change) := sprintf(" on Component %s", [change.component]) if change.component != null

else := ""

# A replace or delete of a stateful resource loses its data: the tier is at least High.
signals contains signal if {
	some change in input.planned_changes
	change.action in {"replace", "delete"}
	change.type in _stateful_types
	signal := {
		"id": sprintf("stateful-%s", [change.action]),
		"message": sprintf("%s of stateful %s%s", [change.action, change.address, _on(change)]),
	}
}

default tier := "low"

tier := "high" if count(signals) > 0

# One result, only when the base holds tier data; without it the check shows no forecast.
deny contains result if {
	input.change_risk_tier != null
	result := {
		"msg": sprintf("Change Risk Tier %s", [tier]),
		"policy_id": policy_id,
		"version": version,
		"tier": tier,
		"signals": signals,
	}
}
