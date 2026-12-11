# Shared by the Policies: the one result shape Conftest reports and Python reads (adapters.conftest).
# Each Policy keeps its own policy_id, version and severity constants and passes them here.
package recoverable.lib

import rego.v1

finding(msg, policy_id, version, severity) := {
	"msg": msg,
	"policy_id": policy_id,
	"version": version,
	"severity": severity,
}
