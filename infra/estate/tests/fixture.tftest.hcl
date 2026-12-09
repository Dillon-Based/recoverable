mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
}
mock_provider "random" {}
run "empty_state" {
  command = plan
}

run "trace_bucket_force_destroy" {
  command = plan
  assert {
    condition     = aws_s3_bucket.traces.force_destroy == true
    error_message = "Trace evidence must not prevent bucket teardown."
  }
}
