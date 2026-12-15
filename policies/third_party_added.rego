# Policy (e): a Third-Party Component added by the change.
# Rego compares and never derives; Python owns what the severity means.
package recoverable.third_party_added

import rego.v1

import data.recoverable.lib

policy_id := "third-party-added"

version := "1.0.0"

severity := "advisory"

deny contains result if {
	some message in lib.added_third_party_messages
	result := lib.finding(message, policy_id, version, severity)
}
