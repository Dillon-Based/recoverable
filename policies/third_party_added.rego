# Policy (e): a Third-Party Component added by the change.
# Rego compares and never derives; Python owns what the severity means.
package recoverable.third_party_added

import rego.v1

import data.recoverable.lib

policy_id := "third-party-added"

version := "1.0.0"

severity := "advisory"

deny contains result if {
	some c in input.proposed.components
	c.third_party
	not c.id in {x.id | some x in input.base.components}
	result := lib.finding(sprintf("added Third-Party Component %s", [c.id]), policy_id, version, severity)
}
