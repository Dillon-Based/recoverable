# Policy (e): a Third-Party Component added by the change.
# Rego compares and never derives; Python owns what the severity means.
package recoverable.third_party_added

import rego.v1

import data.recoverable.lib

policy_id := "third-party-added"

version := "1.0.0"

severity := "advisory"

deny contains result if {
	some id in lib.added_third_parties
	result := lib.finding(sprintf("added Third-Party Component %s", [id]), policy_id, version, severity)
}
