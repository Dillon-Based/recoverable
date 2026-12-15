# Tier-control Policy: a change whose Change Risk Tier expects a tested rollback shows it with the `rollback-tested` label.
# The tier and the controls it expects come from the change-risk-tier Policy and the base tier data; the labels come
# from the GitHub API through the policy input (`labels`). Rego compares only. Advisory: it never gates.
package recoverable.tier_control_rollback_tested

import rego.v1

import data.recoverable.lib

policy_id := "tier-control-rollback-tested"

version := "1.0.0"

severity := "advisory"

control := "rollback-tested"

deny contains result if {
	tier := lib.missing_control(control)
	result := lib.finding(lib.control_message(tier, control, "a tested rollback"), policy_id, version, severity)
}
