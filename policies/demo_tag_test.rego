package recoverable.demo_tag_test

import rego.v1

import data.recoverable.demo_tag

test_tagged_resources_and_one_without_tags_all_are_allowed if {
	got := demo_tag.deny with input as {"planned_resources": [
		{"address": "aws_ecr_repository.api", "type": "aws_ecr_repository", "tags_all": {"recoverable:demo": "true"}},
		{"address": "aws_ecs_cluster.demo", "type": "aws_ecs_cluster", "tags_all": {"recoverable:demo": "true", "x": "y"}},
	]}
	count(got) == 0
}

test_no_planned_resources_is_allowed if {
	count(demo_tag.deny) == 0 with input as {"planned_resources": []}
}

test_untagged_resource_is_denied_naming_its_address if {
	got := demo_tag.deny with input as {"planned_resources": [
		{"address": "aws_ecr_repository.api", "type": "aws_ecr_repository", "tags_all": {"recoverable:demo": "true"}},
		{"address": "aws_s3_bucket.stray", "type": "aws_s3_bucket", "tags_all": {"team": "x"}},
	]}
	count(got) == 1
	some r in got
	r.policy_id == "demo-tag-missing"
	r.severity == "advisory"
	r.msg == "planned resource aws_s3_bucket.stray has no recoverable:demo tag"
}

test_empty_tags_and_wrong_value_are_denied if {
	got := demo_tag.deny with input as {"planned_resources": [
		{"address": "a.empty", "type": "a", "tags_all": {}},
		{"address": "a.false", "type": "a", "tags_all": {"recoverable:demo": "false"}},
	]}
	count(got) == 2
}
