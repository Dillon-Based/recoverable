# Tier-control Policy: a change whose Change Risk Tier expects a canary shows it with the `canary` label.
# The tier and the controls it expects come from the change-risk-tier Policy and the base tier data; the labels come
# from the GitHub API through the policy input (`labels`). Rego compares only. Advisory: it never gates.
package recoverable.tier_control_canary

import rego.v1

import data.recoverable.lib

policy_id := "tier-control-canary"

version := "1.0.0"

severity := "advisory"

control := "canary"

deny contains result if {
	tier := lib.missing_control(control)
	result := lib.finding(lib.control_message(tier, control, "a canary"), policy_id, version, severity)
}
