# Policy (d): a planned AWS resource without the demo tag.
# The input lists only resources whose planned values have a `tags_all` key, so untaggable resources never reach here.
# Bootstrap-layer resources are not in the estate's proposed plan and are not special-cased.
package recoverable.demo_tag

import rego.v1

policy_id := "demo-tag-missing"

version := "1.0.0"

severity := "advisory"

deny contains result if {
	some resource in input.planned_resources
	object.get(resource.tags_all, "recoverable:demo", "") != "true"
	result := {
		"msg": sprintf("planned resource %s has no recoverable:demo tag", [resource.address]),
		"policy_id": policy_id,
		"version": version,
		"severity": severity,
	}
}
