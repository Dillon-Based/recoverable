# FIS templates for experiments.yaml (ticket 3). One per `adapter: fis` entry, each
# tagged recoverable:demo and recoverable:experiment=<entry name>. They carry no
# recoverable:component tag: that would make Discovery treat a template as part of a
# Component. They share one role; nothing here is applied by tests.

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

resource "aws_iam_role_policy" "fis_experiments" {
  name = "stop-task-and-rds-failover"
  role = aws_iam_role.fis_experiment.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecs:StopTask", "ecs:DescribeTasks"]
        Resource = local.demo_task_arns
      },
      {
        Effect   = "Allow"
        Action   = ["rds:RebootDBInstance", "rds:DescribeDBInstances"]
        Resource = aws_db_instance.postgres.arn
      },
      {
        Effect   = "Allow"
        Action   = "tag:GetResources"
        Resource = "*"
      },
    ]
  })
}

resource "aws_fis_experiment_template" "stop_api" {
  description = "Stop one running api task"
  role_arn    = aws_iam_role.fis_experiment.arn
  tags = {
    "recoverable:demo"       = "true"
    "recoverable:experiment" = "api"
  }

  stop_condition {
    source = "none"
  }

  action {
    name      = "stop-task"
    action_id = "aws:ecs:stop-task"
    target {
      key   = "Tasks"
      value = "api-tasks"
    }
  }

  target {
    name           = "api-tasks"
    resource_type  = "aws:ecs:task"
    selection_mode = "COUNT(1)"
    resource_tag {
      key   = "recoverable:demo"
      value = "true"
    }
    resource_tag {
      key   = "recoverable:component"
      value = "api"
    }
    filter {
      path   = "LastStatus"
      values = ["RUNNING"]
    }
  }

  depends_on = [aws_iam_role_policy.fis_experiments]
}

resource "aws_fis_experiment_template" "stop_payments" {
  description = "Stop one running payments-svc task"
  role_arn    = aws_iam_role.fis_experiment.arn
  tags = {
    "recoverable:demo"       = "true"
    "recoverable:experiment" = "payments-svc"
  }

  stop_condition {
    source = "none"
  }

  action {
    name      = "stop-task"
    action_id = "aws:ecs:stop-task"
    target {
      key   = "Tasks"
      value = "payments-svc-tasks"
    }
  }

  target {
    name           = "payments-svc-tasks"
    resource_type  = "aws:ecs:task"
    selection_mode = "COUNT(1)"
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

  depends_on = [aws_iam_role_policy.fis_experiments]
}

resource "aws_fis_experiment_template" "stop_ledger" {
  description = "Stop one running ledger-svc task"
  role_arn    = aws_iam_role.fis_experiment.arn
  tags = {
    "recoverable:demo"       = "true"
    "recoverable:experiment" = "ledger-svc"
  }

  stop_condition {
    source = "none"
  }

  action {
    name      = "stop-task"
    action_id = "aws:ecs:stop-task"
    target {
      key   = "Tasks"
      value = "ledger-svc-tasks"
    }
  }

  target {
    name           = "ledger-svc-tasks"
    resource_type  = "aws:ecs:task"
    selection_mode = "COUNT(1)"
    resource_tag {
      key   = "recoverable:demo"
      value = "true"
    }
    resource_tag {
      key   = "recoverable:component"
      value = "ledger-svc"
    }
    filter {
      path   = "LastStatus"
      values = ["RUNNING"]
    }
  }

  depends_on = [aws_iam_role_policy.fis_experiments]
}

resource "aws_fis_experiment_template" "postgres" {
  description = "Reboot recoverable-postgres with a forced Multi-AZ failover"
  role_arn    = aws_iam_role.fis_experiment.arn
  tags = {
    "recoverable:demo"       = "true"
    "recoverable:experiment" = "postgres"
  }

  stop_condition {
    source = "none"
  }

  action {
    name      = "failover-postgres"
    action_id = "aws:rds:reboot-db-instances"
    parameter {
      key   = "forceFailover"
      value = "true"
    }
    target {
      key   = "DBInstances"
      value = "postgres-instance"
    }
  }

  target {
    name           = "postgres-instance"
    resource_type  = "aws:rds:db"
    selection_mode = "ALL"
    resource_arns  = [aws_db_instance.postgres.arn]
  }

  depends_on = [aws_iam_role_policy.fis_experiments]
}

resource "aws_fis_experiment_template" "redis" {
  description = "Blackhole payments-svc egress to redis (6379) for 1 minute"
  role_arn    = aws_iam_role.fis_experiment.arn
  tags = {
    "recoverable:demo"       = "true"
    "recoverable:experiment" = "redis"
  }

  stop_condition {
    source = "none"
  }

  action {
    name      = "blackhole-redis"
    action_id = "aws:ecs:task-network-blackhole-port"
    parameter {
      key   = "duration"
      value = "PT1M"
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

resource "aws_fis_experiment_template" "redis_forced_abort" {
  description = "Blackhole payments-svc egress to redis (6379) for 8 minutes, past the abort deadline"
  role_arn    = aws_iam_role.fis_experiment.arn
  tags = {
    "recoverable:demo"       = "true"
    "recoverable:experiment" = "redis-forced-abort"
  }

  stop_condition {
    source = "none"
  }

  action {
    name      = "blackhole-redis"
    action_id = "aws:ecs:task-network-blackhole-port"
    parameter {
      key   = "duration"
      value = "PT8M"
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
