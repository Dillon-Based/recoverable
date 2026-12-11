package recoverable.concentration_test

import rego.v1

import data.recoverable.concentration

test_unchanged_and_narrowed_risks_are_allowed if {
	got := concentration.deny with input as {"concentration_risks": {
		"base": {"db": ["a", "b"], "cache": ["a", "b", "c"]},
		"proposed": {"db": ["a", "b"], "cache": ["a", "b"]},
	}}
	count(got) == 0
}

test_removed_risk_is_allowed if {
	got := concentration.deny with input as {"concentration_risks": {"base": {"db": ["a", "b"]}, "proposed": {}}}
	count(got) == 0
}

test_new_risk_is_denied_naming_it if {
	got := concentration.deny with input as {"concentration_risks": {"base": {}, "proposed": {"db": ["a", "b"]}}}
	count(got) == 1
	some r in got
	r.policy_id == "concentration-risk-new-or-widened"
	r.severity == "advisory"
	r.msg == "new Concentration Risk db: a, b"
}

test_widened_risk_is_denied_naming_it if {
	got := concentration.deny with input as {"concentration_risks": {
		"base": {"db": ["a", "b"], "cache": ["a", "b"]},
		"proposed": {"db": ["a", "b", "c"], "cache": ["a", "b"]},
	}}
	count(got) == 1
	some r in got
	r.msg == "widened Concentration Risk db: a, b, c"
}
