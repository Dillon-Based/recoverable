# Tier-control Policy: a change whose Change Risk Tier expects a staffed deploy window shows it with the `deploy-window` label.
# The tier and the controls it expects come from the change-risk-tier Policy and the base tier data; the labels come
# from the GitHub API through the policy input (`labels`). Rego compares only. Advisory: it never gates.
package recoverable.tier_control_deploy_window

import rego.v1

import data.recoverable.lib

policy_id := "tier-control-deploy-window"

version := "1.0.0"

severity := "advisory"

control := "deploy-window"

deny contains result if {
	tier := lib.missing_control(control)
	result := lib.finding(lib.control_message(tier, control, "a staffed deploy window"), policy_id, version, severity)
}
