# Policy (b): a Concentration Risk that is new, or depended on by more Business Services than on the base graph.
# Risks come from core.graph through the input; Rego only compares them.
package recoverable.concentration

import rego.v1

import data.recoverable.lib

policy_id := "concentration-risk-new-or-widened"

version := "1.0.0"

severity := "advisory"

deny contains result if {
	some message in lib.concentration_risk_messages
	result := lib.finding(message, policy_id, version, severity)
}
