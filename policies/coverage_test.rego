package recoverable.coverage_test

import rego.v1

import data.recoverable.coverage

test_every_service_at_or_above_80_is_allowed if {
	got := coverage.deny with input as {"coverage": {"proposed": {
		"checkout": {"passing": 4, "total": 5},
		"payments": {"passing": 5, "total": 5},
	}}}
	count(got) == 0
}

test_service_below_80_is_denied_naming_service_and_figure if {
	got := coverage.deny with input as {"coverage": {"proposed": {
		"checkout": {"passing": 4, "total": 5},
		"payments": {"passing": 79, "total": 100},
	}}}
	count(got) == 1
	some r in got
	r.policy_id == "coverage-below-80"
	r.severity == "advisory"
	r.msg == "Business Service payments has Coverage 79/100 (79%), below 80%"
}

test_service_without_critical_dependencies_is_allowed if {
	got := coverage.deny with input as {"coverage": {"proposed": {"checkout": {"passing": 0, "total": 0}}}}
	count(got) == 0
}
