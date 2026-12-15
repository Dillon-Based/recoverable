package recoverable.tier_control_rollback_tested_test

import rego.v1

import data.recoverable.tier_control_rollback_tested
import data.recoverable.tier_control_test as fixtures

_deny(overrides) := got if {
	doc := fixtures.with_overrides(fixtures.quiet, overrides)
	got := tier_control_rollback_tested.deny with input as doc
}

_one(overrides) := fixtures.one(_deny(overrides), "tier-control-rollback-tested")

test_high_without_the_label_is_a_finding if {
	r := _one(fixtures.high)
	contains(r.msg, "Change Risk Tier high expects")
	contains(r.msg, "`rollback-tested`")
}

test_high_with_the_label_is_no_finding if {
	count(_deny(object.union(fixtures.high, {"labels": ["rollback-tested"]}))) == 0
}

test_unrelated_labels_do_not_show_the_control if {
	_one(object.union(fixtures.high, {"labels": ["bug", "docs"]}))
}

test_medium_without_the_label_is_a_finding if {
	r := _one(fixtures.medium)
	r.msg == "Change Risk Tier medium expects a tested rollback: add the `rollback-tested` label to the pull request once it has one"
}

test_low_expects_nothing if {
	count(_deny({})) == 0
}

test_no_changed_component_is_no_finding if {
	count(_deny(object.union(fixtures.high, {"changed_components": []}))) == 0
}

test_tier_data_without_controls_is_no_finding if {
	count(_deny(object.union(fixtures.high, {"change_risk_tier": object.remove(fixtures.tier_data, ["controls"])}))) == 0
	count(_deny(object.union(fixtures.high, {"change_risk_tier": object.union(fixtures.tier_data, {"controls": null})}))) == 0
}

# Without the tier result there is no tier to judge, though `tier` alone is High for a stateful replace.
test_incomplete_tier_data_is_no_finding if {
	count(_deny(object.union(fixtures.high, {"change_risk_tier": object.remove(fixtures.tier_data, ["combine"])}))) == 0
}

test_no_tier_data_is_no_finding if {
	count(_deny(object.union(fixtures.high, {"change_risk_tier": null}))) == 0
}
