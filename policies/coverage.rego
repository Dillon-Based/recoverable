# Policy (a): a Business Service whose proposed Coverage is below 80%.
# Coverage is computed by core.status and passed in as counts; Rego only compares them.
package recoverable.coverage

import rego.v1

policy_id := "coverage-below-80"

version := "1.0.0"

severity := "advisory"

# passing / total < 80%, in integers so exactly 80% passes.
deny contains result if {
	some service, c in input.coverage.proposed
	c.total > 0
	c.passing * 100 < 80 * c.total
	result := {
		"msg": sprintf("Business Service %s has Coverage %d/%d (%d%%), below 80%%", [service, c.passing, c.total, floor((c.passing * 100) / c.total)]),
		"policy_id": policy_id,
		"version": version,
		"severity": severity,
	}
}
