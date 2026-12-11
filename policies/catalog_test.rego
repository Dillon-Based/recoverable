package recoverable.catalog_test

import rego.v1

import data.recoverable.catalog

complete := {
	"probe": {"method": "GET", "path": "/health", "timeout_s": 5, "expect_status": [200]},
	"impact_tolerance": {"seconds": 180, "label": "scaled"},
}

test_complete_entry_is_allowed if {
	got := catalog.deny with input as {"catalog": {"services": {"checkout": complete}}}
	count(got) == 0
}

test_entry_without_probe_is_denied_naming_service_and_field if {
	got := catalog.deny with input as {"catalog": {"services": {
		"checkout": object.remove(complete, ["probe"]),
		"payments": complete,
	}}}
	count(got) == 1
	some r in got
	r.policy_id == "catalog-entry-incomplete"
	r.severity == "advisory"
	r.msg == "Business Service checkout has no Probe"
}

test_entry_without_impact_tolerance_is_denied_naming_service_and_field if {
	got := catalog.deny with input as {"catalog": {"services": {"checkout": object.remove(complete, ["impact_tolerance"])}}}
	count(got) == 1
	some r in got
	r.msg == "Business Service checkout has no Impact Tolerance"
}

test_entry_with_neither_names_both if {
	got := catalog.deny with input as {"catalog": {"services": {"checkout": {}}}}
	count(got) == 1
	some r in got
	r.msg == "Business Service checkout has no Probe and no Impact Tolerance"
}
