# FIS spike (ticket 3, R-007): blackhole payments-svc -> redis and nothing else.
# Egress on 6379 only, so ALB and SSM traffic are untouched. Run it with
# scripts/fis_spike.sh. The role name is fixed so epic-experiments can reuse it.

locals {
  # This cluster's tasks; used to scope the experiment role.
  demo_task_arns = "arn:aws:ecs:us-east-1:${data.aws_caller_identity.current.account_id}:task/${aws_ecs_cluster.demo.name}/*"
}

resource "aws_iam_role" "fis_experiment" {
  name = "recoverable-fis-experiment"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "fis.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })
}

resource "aws_iam_role_policy" "fis_experiment" {
  name = "blackhole-port-ecs"
  role = aws_iam_role.fis_experiment.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecs:DescribeTasks"
        Resource = local.demo_task_arns
      },
      {
        Effect   = "Allow"
        Action   = ["tag:GetResources", "ssm:ListCommands", "ssm:CancelCommand"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = "ssm:SendCommand"
        Resource = "arn:aws:ssm:us-east-1::document/AWSFIS-Run-Network-Blackhole-Port-ECS"
      },
      {
        Effect   = "Allow"
        Action   = "ssm:SendCommand"
        Resource = "arn:aws:ssm:us-east-1:${data.aws_caller_identity.current.account_id}:managed-instance/*"
        Condition = {
          StringLike = { "ssm:resourceTag/ECS_TASK_ARN" = local.demo_task_arns }
        }
      },
    ]
  })
}

resource "aws_fis_experiment_template" "redis_blackhole_spike" {
  description = "Spike: blackhole egress to redis (port 6379) from payments-svc"
  role_arn    = aws_iam_role.fis_experiment.arn

  stop_condition {
    source = "none"
  }

  action {
    name      = "blackhole-redis"
    action_id = "aws:ecs:task-network-blackhole-port"
    parameter {
      key   = "duration"
      value = "PT2M"
    }
    parameter {
      key   = "port"
      value = "6379"
    }
    parameter {
      key   = "trafficType"
      value = "egress"
    }
    # Required on Fargate.
    parameter {
      key   = "useEcsFaultInjectionEndpoints"
      value = "true"
    }
    target {
      key   = "Tasks"
      value = "payments-svc-tasks"
    }
  }

  # Both tags must match (FIS ANDs them).
  target {
    name           = "payments-svc-tasks"
    resource_type  = "aws:ecs:task"
    selection_mode = "ALL"
    resource_tag {
      key   = "recoverable:demo"
      value = "true"
    }
    resource_tag {
      key   = "recoverable:component"
      value = "payments-svc"
    }
    filter {
      path   = "LastStatus"
      values = ["RUNNING"]
    }
  }

  depends_on = [aws_iam_role_policy.fis_experiment]
}

output "fis_spike_template_id" {
  value = aws_fis_experiment_template.redis_blackhole_spike.id
}
