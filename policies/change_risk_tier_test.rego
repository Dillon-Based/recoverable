package recoverable.change_risk_tier_test

import rego.v1

import data.recoverable.change_risk_tier

_points := {
	"all-business-services-reached": 2,
	"concentration-risk-new-or-widened": 2,
	"irreversible-change": 2,
	"large-change": 1,
	"stateful-delete": 2,
	"stateful-replace": 2,
	"third-party-added": 2,
	"untested-or-failing-dependency": 2,
}

_tier_data := {
	"version": 1,
	"stateful_types": ["aws_db_instance", "aws_elasticache_cluster"],
	"force_replace": {},
	"large_change_resources": 3,
	"combine": {"points": _points, "thresholds": {"medium": 2, "high": 3}},
	"controls": {"low": [], "medium": ["rollback-tested"], "high": ["rollback-tested", "canary", "deploy-window"]},
}

_postgres(action) := {
	"address": "aws_db_instance.postgres",
	"type": "aws_db_instance",
	"component": "postgres",
	"action": action,
}

_updates(n) := [change |
	some i in numbers.range(1, n)
	change := {
		"address": sprintf("aws_ecs_service.s%d", [i]),
		"type": "aws_ecs_service",
		"component": "api",
		"action": "update",
	}
]

# A change in which no signal fires; each test overrides what its signal reads.
_quiet := {
	"planned_changes": _updates(1),
	"changed_components": [{"component": "api", "blast_radius": ["a"]}],
	"dependency_statuses": [{"business_service": "a", "component": "api", "status": "Passing"}],
	"concentration_risks": {"base": {}, "proposed": {}},
	"base": {"components": [{"id": "api", "third_party": false}]},
	"proposed": {"components": [{"id": "api", "third_party": false}]},
	"catalog": {"services": {"a": {}, "b": {}}},
	"change_risk_tier": _tier_data,
}

_result(overrides) := r if {
	got := change_risk_tier.deny with input as object.union(_quiet, overrides)
	count(got) == 1
	some r in got
	r.policy_id == "change-risk-tier"
	r.version == "2.0.0"
}

_one(changes) := _result({"planned_changes": changes})

_ids(r) := {s.id | some s in r.signals}

_status(status) := {"dependency_statuses": [{"business_service": "a", "component": "api", "status": status}]}

_risks(base, proposed) := {"concentration_risks": {"base": base, "proposed": proposed}}

_third_party_added := {"proposed": {"components": [
	{"id": "api", "third_party": false},
	{"id": "card-network", "third_party": true},
]}}

_reaches_all := {"changed_components": [
	{"component": "api", "blast_radius": ["a"]},
	{"component": "ledger-svc", "blast_radius": ["b"]},
]}

# Whole keys are replaced, not merged, so a key an override leaves out of the tier data stays out.
_without_tier(overrides) if {
	got := change_risk_tier.deny with input as object.union(object.remove(_quiet, object.keys(overrides)), overrides)
	count(got) == 0
}

test_no_signal_is_low if {
	r := _result({})
	r.tier == "low"
	count(r.signals) == 0
}

test_stateful_replace_is_high if {
	r := _one([_postgres("replace")])
	r.tier == "high"
	r.signals == {
		{"id": "stateful-replace", "message": "replace of stateful aws_db_instance.postgres on Component postgres"},
		{
			"id": "irreversible-change",
			"message": "replace of aws_db_instance.postgres on Component postgres destroys its data, so reverting the change does not restore it",
		},
	}
}

test_stateful_delete_is_high if {
	r := _one([_postgres("delete")])
	r.tier == "high"
	_ids(r) == {"stateful-delete", "irreversible-change"}
	some s in r.signals
	s.message == "delete of stateful aws_db_instance.postgres on Component postgres"
}

test_stateful_update_is_low if {
	r := _one([_postgres("update")])
	r.tier == "low"
	count(r.signals) == 0
}

# Also the failing case of irreversible-change: a replace that loses no data.
test_non_stateful_replace_is_low if {
	r := _one([{"address": "aws_ecs_service.api", "type": "aws_ecs_service", "component": "api", "action": "replace"}])
	r.tier == "low"
	count(r.signals) == 0
}

test_irreversible_change_fires_on_a_stateful_delete if {
	r := _one([_postgres("delete")])
	"irreversible-change" in _ids(r)
}

test_irreversible_change_does_not_fire_on_a_stateful_create if {
	r := _one([_postgres("create")])
	not "irreversible-change" in _ids(r)
}

test_untagged_stateful_delete_names_no_component if {
	r := _one([{"address": "aws_db_instance.x", "type": "aws_db_instance", "component": null, "action": "delete"}])
	r.tier == "high"
	some s in r.signals
	s == {"id": "stateful-delete", "message": "delete of stateful aws_db_instance.x"}
}

test_untested_dependency_fires if {
	r := _result(_status("Untested"))
	r.tier == "medium"
	r.signals == {{"id": "untested-or-failing-dependency", "message": "Untested Dependency of a on changed Component api"}}
}

test_failing_dependency_fires if {
	r := _result(_status("Failing"))
	_ids(r) == {"untested-or-failing-dependency"}
}

test_stale_and_passing_dependencies_do_not_fire if {
	stale := _result(_status("Stale"))
	count(stale.signals) == 0
	passing := _result(_status("Passing"))
	count(passing.signals) == 0
}

test_two_untested_pairs_count_once if {
	r := _result({"dependency_statuses": [
		{"business_service": "a", "component": "api", "status": "Untested"},
		{"business_service": "b", "component": "api", "status": "Untested"},
	]})
	count(r.signals) == 2
	r.tier == "medium"
}

test_new_concentration_risk_fires if {
	r := _result(_risks({}, {"db": ["a", "b"]}))
	r.tier == "medium"
	r.signals == {{"id": "concentration-risk-new-or-widened", "message": "new Concentration Risk db: a, b"}}
}

test_widened_concentration_risk_fires if {
	r := _result(_risks({"db": ["a", "b"]}, {"db": ["a", "b", "c"]}))
	r.signals == {{"id": "concentration-risk-new-or-widened", "message": "widened Concentration Risk db: a, b, c"}}
}

test_unchanged_concentration_risk_does_not_fire if {
	r := _result(_risks({"db": ["a", "b"]}, {"db": ["a", "b"]}))
	r.tier == "low"
	count(r.signals) == 0
}

test_added_third_party_fires if {
	r := _result(_third_party_added)
	r.tier == "medium"
	r.signals == {{"id": "third-party-added", "message": "added Third-Party Component card-network"}}
}

test_unchanged_third_party_does_not_fire if {
	graph := {"components": [{"id": "card-network", "third_party": true}]}
	r := _result({"base": graph, "proposed": graph})
	count(r.signals) == 0
}

test_blast_radii_covering_every_business_service_fire if {
	r := _result(_reaches_all)
	r.tier == "medium"
	r.signals == {{"id": "all-business-services-reached", "message": "the changed Components reach every Business Service: a, b"}}
}

test_blast_radii_missing_a_business_service_do_not_fire if {
	r := _result({"changed_components": [{"component": "api", "blast_radius": ["a"]}]})
	count(r.signals) == 0
}

test_large_change_fires_at_the_threshold_and_alone_is_low if {
	r := _one(_updates(3))
	r.tier == "low"
	r.signals == {{"id": "large-change", "message": "large change: 3 planned resource changes, at least 3"}}
}

test_one_below_the_threshold_is_not_a_large_change if {
	r := _one(_updates(2))
	count(r.signals) == 0
}

test_two_signals_are_high if {
	r := _result(object.union(_status("Untested"), _third_party_added))
	r.tier == "high"
}

test_one_signal_and_a_large_change_are_high if {
	r := _result(object.union(_risks({}, {"db": ["a", "b"]}), {"planned_changes": _updates(3)}))
	_ids(r) == {"concentration-risk-new-or-widened", "large-change"}
	r.tier == "high"
}

test_an_edited_threshold_or_points_move_the_tier if {
	raised := _result(object.union(_status("Untested"), {"change_risk_tier": {"combine": {"thresholds": {"medium": 100, "high": 100}}}}))
	raised.tier == "low"
	heavier := _result(object.union(_status("Untested"), {"change_risk_tier": {"combine": {"points": {"untested-or-failing-dependency": 3}}}}))
	heavier.tier == "high"
}

test_stateful_replace_is_high_even_with_thresholds_raised_and_no_points if {
	data_ := object.union(_tier_data, {"combine": {
		"points": {id: 0 | some id, _ in _points},
		"thresholds": {"medium": 100, "high": 100},
	}})
	r := _result({"planned_changes": [_postgres("replace")], "change_risk_tier": data_})
	r.tier == "high"
}

test_points_missing_any_signal_id_give_no_result if {
	every id, _ in _points {
		_without_tier({"change_risk_tier": object.remove(_tier_data, ["combine"])})
		data_ := json.remove(_tier_data, [sprintf("combine/points/%s", [id])])
		_without_tier({"change_risk_tier": data_})
	}
}

test_incomplete_data_gives_no_result_even_for_a_stateful_replace if {
	every path in ["large_change_resources", "combine", "combine/thresholds", "combine/points"] {
		data_ := json.remove(_tier_data, [path])
		_without_tier({"planned_changes": [_postgres("replace")], "change_risk_tier": data_})
	}
}

# Python writes an absent key as null, and every number is above null.
test_null_keys_give_no_result if {
	_without_tier({"change_risk_tier": object.union(_tier_data, {"large_change_resources": null})})
	_without_tier({"change_risk_tier": object.union(_tier_data, {"combine": null})})
	_without_tier({"change_risk_tier": object.union(_tier_data, {"combine": {"thresholds": null}})})
}

test_no_tier_data_is_no_result if {
	absent := change_risk_tier.deny with input as {"planned_changes": [_postgres("replace")]}
	count(absent) == 0
	_without_tier({"change_risk_tier": null})
}
