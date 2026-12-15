# Fixtures the three tier-control Policies' tests share: a change in which no tier signal fires, scored by the real
# change-risk-tier Policy, and overrides that make it Medium or High. Kept apart from change_risk_tier_test.rego, so
# a copy of policies/ without the tier Policy's files still compiles.
package recoverable.tier_control_test

import rego.v1

tier_data := {
	"version": 1,
	"stateful_types": ["aws_db_instance"],
	"force_replace": {},
	"large_change_resources": 10,
	"combine": {
		"points": {
			"all-business-services-reached": 2,
			"concentration-risk-new-or-widened": 2,
			"irreversible-change": 2,
			"large-change": 1,
			"stateful-delete": 2,
			"stateful-replace": 2,
			"third-party-added": 2,
			"untested-or-failing-dependency": 2,
		},
		"thresholds": {"medium": 2, "high": 3},
	},
	"controls": {"low": [], "medium": ["rollback-tested"], "high": ["rollback-tested", "canary", "deploy-window"]},
}

# Low: no signal fires, and no label.
quiet := {
	"planned_changes": [{"address": "aws_ecs_service.api", "type": "aws_ecs_service", "component": "api", "action": "update"}],
	"changed_components": [{"component": "api", "blast_radius": ["a"]}],
	"dependency_statuses": [{"business_service": "a", "component": "api", "status": "Passing"}],
	"concentration_risks": {"base": {}, "proposed": {}},
	"base": {"components": [{"id": "api", "third_party": false}]},
	"proposed": {"components": [{"id": "api", "third_party": false}]},
	"catalog": {"services": {"a": {}, "b": {}}},
	"change_risk_tier": tier_data,
	"labels": [],
}

# A postgres replace: High whatever else the change does.
high := {"planned_changes": [{
	"address": "aws_db_instance.postgres",
	"type": "aws_db_instance",
	"component": "postgres",
	"action": "replace",
}]}

# One signal: Medium.
medium := {"dependency_statuses": [{"business_service": "a", "component": "api", "status": "Untested"}]}

# `base` with each key of `overrides` replacing its whole value, not merged into it.
with_overrides(base, overrides) := object.union(object.remove(base, object.keys(overrides)), overrides)

# The one result in `got`, an advisory finding of `policy_id` at version 1.0.0.
one(got, policy_id) := r if {
	count(got) == 1
	some r in got
	r.policy_id == policy_id
	r.version == "1.0.0"
	r.severity == "advisory"
}
