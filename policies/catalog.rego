# Policy (c): a catalog entry with no Probe or no Impact Tolerance.
# The input carries the catalog as the lenient loader returns it, so an absent field stays visible here;
# strict validation (`recoverable catalog validate`) refuses the same entry in its own CI job.
package recoverable.catalog

import rego.v1

policy_id := "catalog-entry-incomplete"

version := "1.0.0"

severity := "advisory"

fields := {"probe": "Probe", "impact_tolerance": "Impact Tolerance"}

missing(entry) := [name |
	some key in ["probe", "impact_tolerance"]
	not entry[key]
	name := fields[key]
]

deny contains result if {
	some service, entry in input.catalog.services
	gaps := missing(entry)
	count(gaps) > 0
	result := {
		"msg": sprintf("Business Service %s has no %s", [service, concat(" and no ", gaps)]),
		"policy_id": policy_id,
		"version": version,
		"severity": severity,
	}
}
