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
