package recoverable.change_risk_tier_test

import rego.v1

import data.recoverable.change_risk_tier

_tier_data := {"version": 1, "stateful_types": ["aws_db_instance", "aws_elasticache_cluster"], "force_replace": {}}

_postgres(action) := {
	"address": "aws_db_instance.postgres",
	"type": "aws_db_instance",
	"component": "postgres",
	"action": action,
}

_one(changes) := r if {
	got := change_risk_tier.deny with input as {"planned_changes": changes, "change_risk_tier": _tier_data}
	count(got) == 1
	some r in got
	r.policy_id == "change-risk-tier"
	r.version == "1.0.0"
}

test_stateful_replace_is_high if {
	r := _one([_postgres("replace")])
	r.tier == "high"
	r.signals == {{"id": "stateful-replace", "message": "replace of stateful aws_db_instance.postgres on Component postgres"}}
}

test_stateful_delete_is_high if {
	r := _one([_postgres("delete")])
	r.tier == "high"
	r.signals == {{"id": "stateful-delete", "message": "delete of stateful aws_db_instance.postgres on Component postgres"}}
}

test_stateful_update_is_low if {
	r := _one([_postgres("update")])
	r.tier == "low"
	count(r.signals) == 0
}

test_non_stateful_replace_is_low if {
	r := _one([{"address": "aws_ecs_service.api", "type": "aws_ecs_service", "component": "api", "action": "replace"}])
	r.tier == "low"
	count(r.signals) == 0
}

test_untagged_stateful_delete_names_no_component if {
	r := _one([{"address": "aws_db_instance.x", "type": "aws_db_instance", "component": null, "action": "delete"}])
	r.tier == "high"
	r.signals == {{"id": "stateful-delete", "message": "delete of stateful aws_db_instance.x"}}
}

test_no_tier_data_is_no_result if {
	absent := change_risk_tier.deny with input as {"planned_changes": [_postgres("replace")]}
	count(absent) == 0
	null_data := change_risk_tier.deny with input as {"planned_changes": [_postgres("replace")], "change_risk_tier": null}
	count(null_data) == 0
}
