mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
  }
}
variables {
  state_bucket_name = "recoverable-fixture-state"
  budget_email      = "budget@example.invalid"
}
run "empty_state" {
  command = plan
}
