# AWS FIS SSM-agent sidecar for fault-target tasks (api, payments-svc,
# ledger-svc), per the FIS ECS task-action docs:
# https://docs.aws.amazon.com/fis/latest/userguide/ecs-task-actions.html
# The sidecar registers each task as an SSM managed instance tagged with its
# ECS_TASK_ARN, which is how FIS resolves aws:ecs:task targets. Task
# definitions also set enable_fault_injection = true and pid_mode = "task".
# FIS experiment templates are out of scope here (entry 3).

resource "aws_iam_role" "fis_managed_instance" {
  name_prefix = "recoverable-fis-ssm-mi-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ssm.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "fis_managed_instance_core" {
  role       = aws_iam_role.fis_managed_instance.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# The root sidecar image shares the managed-instance credentials with its
# cleanup trap, so the docs grant the cleanup calls here too.
resource "aws_iam_role_policy" "fis_managed_instance_cleanup" {
  name = "sidecar-cleanup"
  role = aws_iam_role.fis_managed_instance.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["ssm:DeleteActivation", "ssm:DeregisterManagedInstance"]
      Resource = "*"
    }]
  })
}

# Attached to each fault-target task role.
resource "aws_iam_policy" "fis_sidecar" {
  name_prefix = "recoverable-fis-sidecar-"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ssm:CreateActivation",
          "ssm:AddTagsToResource",
          "ssm:DeleteActivation",
          "ssm:DeregisterManagedInstance",
        ]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = "iam:PassRole"
        Resource = aws_iam_role.fis_managed_instance.arn
      },
    ]
  })
}

locals {
  # Container definition from the docs; callers merge in their logConfiguration.
  fis_sidecar = {
    name       = "amazon-ssm-agent"
    image      = "public.ecr.aws/amazon-ssm-agent/amazon-ssm-agent:latest"
    cpu        = 0
    essential  = false
    entryPoint = []
    command    = ["/bin/bash", "-c", file("${path.module}/fis-ssm-sidecar.sh")]
    environment = [
      { name = "MANAGED_INSTANCE_ROLE_NAME", value = aws_iam_role.fis_managed_instance.name },
    ]
  }
}
