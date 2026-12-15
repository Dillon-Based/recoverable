package recoverable.tier_control_canary_test

import rego.v1

import data.recoverable.tier_control_canary
import data.recoverable.tier_control_test as fixtures

_high := fixtures.high

_medium := fixtures.medium

# Each key of `overrides` replaces the quiet change's whole value.
_deny(overrides) := got if {
	got := tier_control_canary.deny with input as object.union(object.remove(fixtures.quiet, object.keys(overrides)), overrides)
}

_one(overrides) := r if {
	got := _deny(overrides)
	count(got) == 1
	some r in got
	r.policy_id == "tier-control-canary"
	r.version == "1.0.0"
	r.severity == "advisory"
}

test_high_without_the_label_is_a_finding if {
	r := _one(_high)
	contains(r.msg, "Change Risk Tier high expects")
	contains(r.msg, "`canary`")
}

test_high_with_the_label_is_no_finding if {
	count(_deny(object.union(_high, {"labels": ["canary"]}))) == 0
}

test_unrelated_labels_do_not_show_the_control if {
	_one(object.union(_high, {"labels": ["bug", "docs"]}))
}

test_medium_does_not_expect_it if {
	count(_deny(_medium)) == 0
}

test_low_expects_nothing if {
	count(_deny({})) == 0
}

test_no_changed_component_is_no_finding if {
	count(_deny(object.union(_high, {"changed_components": []}))) == 0
}

test_tier_data_without_controls_is_no_finding if {
	count(_deny(object.union(_high, {"change_risk_tier": object.remove(fixtures.tier_data, ["controls"])}))) == 0
	count(_deny(object.union(_high, {"change_risk_tier": object.union(fixtures.tier_data, {"controls": null})}))) == 0
}

# Without the tier result there is no tier to judge, though `tier` alone is High for a stateful replace.
test_incomplete_tier_data_is_no_finding if {
	count(_deny(object.union(_high, {"change_risk_tier": object.remove(fixtures.tier_data, ["combine"])}))) == 0
}

test_no_tier_data_is_no_finding if {
	count(_deny(object.union(_high, {"change_risk_tier": null}))) == 0
}
