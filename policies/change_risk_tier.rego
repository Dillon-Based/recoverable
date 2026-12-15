# The change-risk-tier Policy: the Change Risk Tier of the planned change and the signals that set it (AD-11).
# Planned changes, changed Components and Dependency Status come from core.policy_input; the tier data (stateful
# types and the rule that combines the signals) comes from the base `policies/` through the input, so a pull request
# cannot loosen its own tier. Rego compares and never walks edges.
# It reports through `deny`, because Conftest queries only `deny`, `violation` and `warn`; adapters.conftest takes
# the result out before reading Policy Findings, so it never gates.
package recoverable.change_risk_tier

import rego.v1

import data.recoverable.lib

policy_id := "change-risk-tier"

version := "2.0.0"

# Every signal this Policy can give; the tier data must give points for each.
_signal_ids := {
	"all-business-services-reached",
	"concentration-risk-new-or-widened",
	"irreversible-change",
	"large-change",
	"stateful-delete",
	"stateful-replace",
	"third-party-added",
	"untested-or-failing-dependency",
}

_stateful_types := {t | some t in input.change_risk_tier.stateful_types}

# A replace or delete of a stateful resource.
_stateful_changes contains change if {
	some change in input.planned_changes
	change.action in {"replace", "delete"}
	change.type in _stateful_types
}

_on(change) := sprintf(" on Component %s", [change.component]) if change.component != null

else := ""

_signal(id, message) := {"id": id, "message": message}

signals contains _signal(id, message) if {
	some change in _stateful_changes
	id := sprintf("stateful-%s", [change.action])
	message := sprintf("%s of stateful %s%s", [change.action, change.address, _on(change)])
}

# Destroying data cannot be undone by reverting the pull request.
signals contains _signal("irreversible-change", message) if {
	some change in _stateful_changes
	message := sprintf(
		"%s of %s%s destroys its data, so reverting the change does not restore it",
		[change.action, change.address, _on(change)],
	)
}

# A Stale Dependency does not count.
signals contains _signal("untested-or-failing-dependency", message) if {
	some dependency in input.dependency_statuses
	dependency.status in {"Untested", "Failing"}
	message := sprintf(
		"%s Dependency of %s on changed Component %s",
		[dependency.status, dependency.business_service, dependency.component],
	)
}

signals contains _signal("concentration-risk-new-or-widened", message) if {
	some component, services in lib.new_risks
	message := sprintf("new Concentration Risk %s: %s", [component, concat(", ", services)])
}

signals contains _signal("concentration-risk-new-or-widened", message) if {
	some component, services in lib.widened_risks
	message := sprintf("widened Concentration Risk %s: %s", [component, concat(", ", services)])
}

signals contains _signal("third-party-added", message) if {
	some id in lib.added_third_parties
	message := sprintf("added Third-Party Component %s", [id])
}

_reached := {service |
	some changed in input.changed_components
	some service in changed.blast_radius
}

signals contains _signal("all-business-services-reached", message) if {
	services := {service | some service, _ in input.catalog.services}
	count(services) > 0
	count(services - _reached) == 0
	message := sprintf("the changed Components reach every Business Service: %s", [concat(", ", sort(services))])
}

# `is_number`, because an absent threshold arrives as null and every number is above null.
signals contains _signal("large-change", message) if {
	threshold := input.change_risk_tier.large_change_resources
	is_number(threshold)
	count(input.planned_changes) >= threshold
	message := sprintf(
		"large change: %d planned resource changes, at least %d",
		[count(input.planned_changes), threshold],
	)
}

# The tier data holds everything the combining rule needs; data that does not gives no result, never a Low.
_complete if {
	is_number(input.change_risk_tier.large_change_resources)
	is_number(input.change_risk_tier.combine.thresholds.medium)
	is_number(input.change_risk_tier.combine.thresholds.high)
	every id in _signal_ids {
		is_number(input.change_risk_tier.combine.points[id])
	}
}

# Points count once for each distinct signal id, however many entries carry it.
_points := sum([input.change_risk_tier.combine.points[id] | some id in {s.id | some s in signals}])

# A replace or delete of a stateful resource is at least High, whatever the tier data says.
tier := "high" if count(_stateful_changes) > 0

else := "high" if {
	_complete
	_points >= input.change_risk_tier.combine.thresholds.high
}

else := "medium" if {
	_complete
	_points >= input.change_risk_tier.combine.thresholds.medium
}

else := "low" if _complete

# One result, only when the base holds complete tier data; without it the check shows no forecast.
deny contains result if {
	_complete
	result := {
		"msg": sprintf("Change Risk Tier %s", [tier]),
		"policy_id": policy_id,
		"version": version,
		"tier": tier,
		"signals": signals,
	}
}
