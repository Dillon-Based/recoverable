# Shared by the Policies: the one result shape Conftest reports and Python reads (adapters.conftest).
# Each Policy keeps its own policy_id, version and severity constants and passes them here.
package recoverable.lib

import rego.v1

finding(msg, policy_id, version, severity) := {
	"msg": msg,
	"policy_id": policy_id,
	"version": version,
	"severity": severity,
}

# The graph changes that Policy (b), Policy (e) and the change-risk-tier Policy all look for, defined once.

# Each Concentration Risk the base graph does not have, with the Business Services that critically depend on it.
new_risks[component] := services if {
	some component, services in input.concentration_risks.proposed
	not component in object.keys(input.concentration_risks.base)
}

# Each Concentration Risk that a Business Service now depends on and did not on the base graph.
widened_risks[component] := services if {
	some component, services in input.concentration_risks.proposed
	before := input.concentration_risks.base[component]
	added := {s | some s in services} - {s | some s in before}
	count(added) > 0
}

# The ids of the Third-Party Components the proposed graph has and the base graph does not.
added_third_parties contains c.id if {
	some c in input.proposed.components
	c.third_party
	not c.id in {x.id | some x in input.base.components}
}

# The message of each new or widened Concentration Risk, worded alike by Policy (b) and the change-risk-tier signal.
concentration_risk_messages contains sprintf("new Concentration Risk %s: %s", [component, concat(", ", services)]) if {
	some component, services in new_risks
}

concentration_risk_messages contains sprintf("widened Concentration Risk %s: %s", [component, concat(", ", services)]) if {
	some component, services in widened_risks
}

# The message of each added Third-Party Component, worded alike by Policy (e) and the change-risk-tier signal.
added_third_party_messages contains sprintf("added Third-Party Component %s", [id]) if {
	some id in added_third_parties
}

# The tier-control Policies: the Change Risk Tier, when the change-risk-tier Policy gave its result for a change to
# a Component, if that tier expects the control's label and the pull request does not have it. The tier comes from
# the Policy's result, never from `tier` alone, which is defined for a stateful change even with incomplete tier data.
missing_control(control) := result.tier if {
	count(input.changed_components) > 0
	some result in data.recoverable.change_risk_tier.deny
	control in input.change_risk_tier.controls[result.tier]
	not control in {label | some label in input.labels}
}

# The tier-control finding's message: the tier, the control and the label to add.
control_message(tier, control, name) := sprintf(
	"Change Risk Tier %s expects %s: add the `%s` label to the pull request once it has one",
	[tier, name, control],
)
