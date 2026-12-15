# CI identities (AD-12). GitHub Actions signs in through OIDC; there are no
# long-lived keys. Policies build their ARNs from the caller identity, so the
# mock-provider plan in tests/fixtures/bootstrap/ holds their full JSON.

data "aws_caller_identity" "current" {}

# One provider per account, owned by another project that also signs in through
# it. Read it only: never create, import or tag it here.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

locals {
  # GitHub's immutable subject (owner@id/repo@id); the plain owner/name form never matches.
  github_subject = "repo:Dillon-Based@111303439/recoverable@1487421023"

  arn_prefix = {
    for service in ["ec2", "fis", "rds", "ssm"] :
    service => "arn:aws:${service}:us-east-1:${data.aws_caller_identity.current.account_id}"
  }
  # infra/estate's cluster is `recoverable-demo`.
  demo_task_arns = "arn:aws:ecs:us-east-1:${data.aws_caller_identity.current.account_id}:task/recoverable-demo/*"

  demo_resource_tag = { StringEquals = { "aws:ResourceTag/recoverable:demo" = "true" } }
  demo_request_tag  = { StringEquals = { "aws:RequestTag/recoverable:demo" = "true" } }

  github_trust = {
    for role, context in { check = "pull_request", forecast = "ref:refs/heads/main", experiment = "environment:experiments" } :
    role => jsonencode({
      Version = "2012-10-17"
      Statement = [{
        Effect    = "Allow"
        Action    = "sts:AssumeRoleWithWebIdentity"
        Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = "${local.github_subject}:${context}"
          }
        }
      }]
    })
  }
}

# --- recoverable-check: pull requests ------------------------------------------

resource "aws_iam_role" "check" {
  name               = "recoverable-check"
  assume_role_policy = local.github_trust["check"]
}

# Only what a `-refresh=false` plan from empty state reads. No ReadOnlyAccess and
# no state access: pull-request code runs under this role, and the estate state
# holds the database password.
resource "aws_iam_role_policy" "check" {
  name   = "plan-reads"
  role   = aws_iam_role.check.id
  policy = local.plan_reads
}

resource "aws_iam_role" "forecast" {
  name               = "recoverable-forecast"
  assume_role_policy = local.github_trust["forecast"]
}

resource "aws_iam_role_policy" "forecast" {
  name   = "plan-reads"
  role   = aws_iam_role.forecast.id
  policy = local.plan_reads
}

output "forecast_role_arn" {
  value = aws_iam_role.forecast.arn
}

locals {
  plan_reads = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["ec2:DescribeAccountAttributes", "ec2:DescribeAvailabilityZones"]
      Resource = "*"
    }]
  })
}

# --- recoverable-experiment: the `experiments` environment ---------------------

resource "aws_iam_role" "experiment" {
  name               = "recoverable-experiment"
  assume_role_policy = local.github_trust["experiment"]
}

# epic-experiments uses this role as is, so it holds that epic's reads and
# rollback as well as its faults.
resource "aws_iam_role_policy" "experiment" {
  name = "experiments"
  role = aws_iam_role.experiment.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "Reads"
        Effect = "Allow"
        Action = [
          "ec2:DescribeAvailabilityZones",
          "ec2:DescribeNetworkInterfaces",
          "ec2:DescribeSecurityGroupRules",
          "ec2:DescribeSecurityGroups",
          "ec2:DescribeSubnets",
          "ecs:DescribeClusters",
          "ecs:DescribeServices",
          "ecs:DescribeTaskDefinition",
          "ecs:DescribeTasks",
          "ecs:ListServices",
          "ecs:ListTagsForResource",
          "ecs:ListTasks",
          "elasticloadbalancing:DescribeLoadBalancers",
          "elasticloadbalancing:DescribeTags",
          "elasticloadbalancing:DescribeTargetGroups",
          "elasticloadbalancing:DescribeTargetHealth",
          "fis:GetAction",
          "fis:GetExperiment",
          "fis:GetExperimentTemplate",
          "fis:ListActions",
          "fis:ListExperimentResolvedTargets",
          "fis:ListExperimentTemplates",
          "fis:ListExperiments",
          "fis:ListTagsForResource",
          "rds:DescribeDBInstances",
          "rds:DescribeEvents",
          "rds:ListTagsForResource",
          "ssm:DescribeInstanceInformation",
          "ssm:GetCommandInvocation",
          "ssm:ListCommandInvocations",
          "ssm:ListCommands",
          "tag:GetResources",
        ]
        Resource = "*"
      },

      # FIS checks StartExperiment on both the template and the new experiment,
      # so the runner must tag each experiment it starts.
      {
        Sid       = "StartFromDemoTemplate"
        Effect    = "Allow"
        Action    = "fis:StartExperiment"
        Resource  = "${local.arn_prefix.fis}:experiment-template/*"
        Condition = local.demo_resource_tag
      },
      {
        Sid       = "StartTaggedExperiment"
        Effect    = "Allow"
        Action    = "fis:StartExperiment"
        Resource  = "${local.arn_prefix.fis}:experiment/*"
        Condition = local.demo_request_tag
      },
      # Needed to tag at start. FIS has no condition key that separates that from
      # later tagging, so this role can also demo-tag an existing untagged
      # experiment and then stop it. Never on templates: that would let the role
      # mark any template as demo and then start it.
      {
        Sid       = "TagExperiment"
        Effect    = "Allow"
        Action    = "fis:TagResource"
        Resource  = "${local.arn_prefix.fis}:experiment/*"
        Condition = local.demo_request_tag
      },
      {
        Sid       = "StopDemoExperiment"
        Effect    = "Allow"
        Action    = "fis:StopExperiment"
        Resource  = "${local.arn_prefix.fis}:experiment/*"
        Condition = local.demo_resource_tag
      },

      # aws_direct (AD-7), with Authorize as the rollback of Revoke.
      {
        Sid       = "StopDemoTask"
        Effect    = "Allow"
        Action    = "ecs:StopTask"
        Resource  = local.demo_task_arns
        Condition = local.demo_resource_tag
      },
      {
        Sid       = "RemoveAndRestoreDemoIngress"
        Effect    = "Allow"
        Action    = ["ec2:AuthorizeSecurityGroupIngress", "ec2:RevokeSecurityGroupIngress"]
        Resource  = "${local.arn_prefix.ec2}:security-group/*"
        Condition = local.demo_resource_tag
      },
      {
        Sid       = "FailOverDemoDatabase"
        Effect    = "Allow"
        Action    = "rds:RebootDBInstance"
        Resource  = "${local.arn_prefix.rds}:db:*"
        Condition = local.demo_resource_tag
      },

      # SendCommand needs the document and the instance. The FIS sidecar tags
      # each managed instance with its task ARN, not with the demo tag.
      {
        Sid      = "SendBlackholeDocument"
        Effect   = "Allow"
        Action   = "ssm:SendCommand"
        Resource = "arn:aws:ssm:us-east-1::document/AWSFIS-Run-Network-Blackhole-Port-ECS"
      },
      {
        Sid      = "SendToDemoTaskInstances"
        Effect   = "Allow"
        Action   = "ssm:SendCommand"
        Resource = "${local.arn_prefix.ssm}:managed-instance/*"
        Condition = {
          StringLike = { "ssm:resourceTag/ECS_TASK_ARN" = local.demo_task_arns }
        }
      },

      # The card-network switch and no other parameter, so the DSN stays unreadable.
      # ListTagsForResource lets the guardrail read the switch's demo tag.
      {
        Sid      = "CardNetworkSwitch"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:ListTagsForResource", "ssm:PutParameter"]
        Resource = "${local.arn_prefix.ssm}:parameter/recoverable/card-network/mode"
      },
    ]
  })
}

output "check_role_arn" {
  value = aws_iam_role.check.arn
}

output "experiment_role_arn" {
  value = aws_iam_role.experiment.arn
}
