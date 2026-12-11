# Policy (b): a Concentration Risk that is new, or depended on by more Business Services than on the base graph.
# Risks come from core.graph through the input; Rego only compares them.
package recoverable.concentration

import rego.v1

policy_id := "concentration-risk-new-or-widened"

version := "1.0.0"

severity := "advisory"

deny contains result if {
	some component, services in input.concentration_risks.proposed
	not component in object.keys(input.concentration_risks.base)
	result := _result(sprintf("new Concentration Risk %s: %s", [component, concat(", ", services)]))
}

deny contains result if {
	some component, services in input.concentration_risks.proposed
	before := input.concentration_risks.base[component]
	added := {s | some s in services} - {s | some s in before}
	count(added) > 0
	result := _result(sprintf("widened Concentration Risk %s: %s", [component, concat(", ", services)]))
}

_result(msg) := {
	"msg": msg,
	"policy_id": policy_id,
	"version": version,
	"severity": severity,
}
