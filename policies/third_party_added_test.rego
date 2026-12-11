package recoverable.third_party_added_test

import rego.v1

import data.recoverable.third_party_added

_base := {"components": [{"id": "api", "third_party": false, "entry_point": true}]}

test_added_third_party_is_denied if {
	proposed := {"components": [
		{"id": "api", "third_party": false, "entry_point": true},
		{"id": "card-network", "third_party": true, "entry_point": false},
	]}
	got := third_party_added.deny with input as {"base": _base, "proposed": proposed}
	count(got) == 1
	some r in got
	r.policy_id == "third-party-added"
	r.severity == "advisory"
}

test_unchanged_third_party_is_allowed if {
	graph := {"components": [{"id": "card-network", "third_party": true, "entry_point": false}]}
	got := third_party_added.deny with input as {"base": graph, "proposed": graph}
	count(got) == 0
}

test_added_non_third_party_is_allowed if {
	proposed := {"components": [
		{"id": "api", "third_party": false, "entry_point": true},
		{"id": "config-svc", "third_party": false, "entry_point": false},
	]}
	got := third_party_added.deny with input as {"base": _base, "proposed": proposed}
	count(got) == 0
}
