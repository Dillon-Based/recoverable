# Payment path: api -> payments-svc -> ledger-svc -> postgres, with
# payments-svc -> redis for idempotency. Services find each other through a
# Cloud Map private DNS namespace.
#
# Planted hidden coupling: payments-svc also reads postgres directly. It looks
# the DSN up by name in SSM at startup; nothing below references the postgres
# instance, its security group or its SSM parameter from a payments-svc
# resource. Its IAM grant is an ARN string built from the account id.

data "aws_caller_identity" "current" {}

locals {
  service_port = 8080
  # By name only, never by resource reference (see header).
  payments_svc_dsn_parameter_arn = "arn:aws:ssm:us-east-1:${data.aws_caller_identity.current.account_id}:parameter/recoverable/postgres/database-url"
}

# --- Service discovery ---------------------------------------------------------

resource "aws_service_discovery_private_dns_namespace" "demo" {
  name = "recoverable.local"
  vpc  = aws_vpc.demo.id
}

resource "aws_service_discovery_service" "payments_svc" {
  name          = "payments-svc"
  force_destroy = true
  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.demo.id
    routing_policy = "MULTIVALUE"
    dns_records {
      ttl  = 5
      type = "A"
    }
  }
  health_check_custom_config {
    failure_threshold = 1
  }
  tags = { "recoverable:component" = "payments-svc" }
}

resource "aws_service_discovery_service" "ledger_svc" {
  name          = "ledger-svc"
  force_destroy = true
  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.demo.id
    routing_policy = "MULTIVALUE"
    dns_records {
      ttl  = 5
      type = "A"
    }
  }
  health_check_custom_config {
    failure_threshold = 1
  }
  tags = { "recoverable:component" = "ledger-svc" }
}

# --- Security groups -------------------------------------------------------------

resource "aws_security_group" "payments_svc" {
  name_prefix = "recoverable-payments-svc-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port       = local.service_port
    to_port         = local.service_port
    protocol        = "tcp"
    security_groups = [aws_security_group.api.id]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = { "recoverable:component" = "payments-svc" }
}

resource "aws_security_group" "ledger_svc" {
  name_prefix = "recoverable-ledger-svc-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port       = local.service_port
    to_port         = local.service_port
    protocol        = "tcp"
    security_groups = [aws_security_group.payments_svc.id, aws_security_group.api.id]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = { "recoverable:component" = "ledger-svc" }
}

# --- Images and logs ---------------------------------------------------------------

resource "aws_ecr_repository" "payments_svc" {
  name         = "recoverable-payments-svc"
  force_delete = true
  tags         = { "recoverable:component" = "payments-svc" }
}

resource "aws_ecr_repository" "ledger_svc" {
  name         = "recoverable-ledger-svc"
  force_delete = true
  tags         = { "recoverable:component" = "ledger-svc" }
}

resource "aws_cloudwatch_log_group" "payments_svc" {
  name              = "/recoverable/payments-svc"
  retention_in_days = 7
}

resource "aws_cloudwatch_log_group" "ledger_svc" {
  name              = "/recoverable/ledger-svc"
  retention_in_days = 7
}

# --- IAM -----------------------------------------------------------------------------

# ledger-svc gets its own execution role: it alone may read the DSN parameter
# to inject it as a container secret.
resource "aws_iam_role" "ledger_svc_execution" {
  name_prefix        = "recoverable-ledger-exec-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

resource "aws_iam_role_policy_attachment" "ledger_svc_execution" {
  role       = aws_iam_role.ledger_svc_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "ledger_svc_secrets" {
  statement {
    actions   = ["ssm:GetParameters"]
    resources = [aws_ssm_parameter.database_url.arn]
  }
}

resource "aws_iam_role_policy" "ledger_svc_secrets" {
  name   = "read-database-url"
  role   = aws_iam_role.ledger_svc_execution.id
  policy = data.aws_iam_policy_document.ledger_svc_secrets.json
}

resource "aws_iam_role" "ledger_svc_task" {
  name_prefix        = "recoverable-ledger-task-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

resource "aws_iam_role_policy_attachment" "ledger_svc_fis_sidecar" {
  role       = aws_iam_role.ledger_svc_task.name
  policy_arn = aws_iam_policy.fis_sidecar.arn
}

resource "aws_iam_role" "payments_svc_task" {
  name_prefix        = "recoverable-payments-task-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

resource "aws_iam_role_policy_attachment" "payments_svc_fis_sidecar" {
  role       = aws_iam_role.payments_svc_task.name
  policy_arn = aws_iam_policy.fis_sidecar.arn
}

data "aws_iam_policy_document" "payments_svc_dsn" {
  statement {
    actions   = ["ssm:GetParameter"]
    resources = [local.payments_svc_dsn_parameter_arn]
  }
}

resource "aws_iam_role_policy" "payments_svc_dsn" {
  name   = "read-dsn-by-name"
  role   = aws_iam_role.payments_svc_task.id
  policy = data.aws_iam_policy_document.payments_svc_dsn.json
}

# --- Task definitions and services -----------------------------------------------------

resource "aws_ecs_task_definition" "payments_svc" {
  family                   = "recoverable-payments-svc"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.payments_svc_task.arn
  enable_fault_injection   = true
  pid_mode                 = "task"
  container_definitions = jsonencode([
    {
      name         = "payments-svc"
      image        = "${aws_ecr_repository.payments_svc.repository_url}:latest"
      essential    = true
      portMappings = [{ containerPort = local.service_port, protocol = "tcp" }]
      environment = [
        { name = "LEDGER_URL", value = "http://${aws_service_discovery_service.ledger_svc.name}.${aws_service_discovery_private_dns_namespace.demo.name}:${local.service_port}" },
        { name = "CARD_NETWORK_URL", value = "http://${aws_service_discovery_service.card_network.name}.${aws_service_discovery_private_dns_namespace.demo.name}:${local.service_port}" },
        { name = "REDIS_HOST", value = aws_elasticache_cluster.redis.cache_nodes[0].address },
        { name = "REDIS_PORT", value = tostring(aws_elasticache_cluster.redis.port) },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.payments_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "payments-svc"
        }
      }
    },
    merge(local.collector, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.payments_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "otel-collector"
        }
      }
    }),
    merge(local.fis_sidecar, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.payments_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "ssm-agent"
        }
      }
    }),
  ])
  tags = { "recoverable:component" = "payments-svc" }
}

resource "aws_ecs_service" "payments_svc" {
  name                  = "recoverable-payments-svc"
  cluster               = aws_ecs_cluster.demo.id
  task_definition       = aws_ecs_task_definition.payments_svc.arn
  desired_count         = 2
  launch_type           = "FARGATE"
  propagate_tags        = "SERVICE"
  wait_for_steady_state = true
  force_new_deployment  = true
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.payments_svc.id]
    assign_public_ip = true
  }
  service_registries {
    registry_arn = aws_service_discovery_service.payments_svc.arn
  }
  # Sidecar IAM is listed so destroy stops the tasks before revoking the
  # permissions their sidecars need to deregister from SSM.
  depends_on = [
    aws_iam_role_policy_attachment.execution,
    aws_iam_role_policy.payments_svc_dsn,
    aws_iam_role_policy_attachment.payments_svc_fis_sidecar,
    aws_iam_role_policy_attachment.fis_managed_instance_core,
    aws_iam_role_policy.fis_managed_instance_cleanup,
  ]
  tags = { "recoverable:component" = "payments-svc" }
}

resource "aws_ecs_task_definition" "ledger_svc" {
  family                   = "recoverable-ledger-svc"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ledger_svc_execution.arn
  task_role_arn            = aws_iam_role.ledger_svc_task.arn
  enable_fault_injection   = true
  pid_mode                 = "task"
  container_definitions = jsonencode([
    {
      name         = "ledger-svc"
      image        = "${aws_ecr_repository.ledger_svc.repository_url}:latest"
      essential    = true
      portMappings = [{ containerPort = local.service_port, protocol = "tcp" }]
      secrets      = [{ name = "DATABASE_URL", valueFrom = aws_ssm_parameter.database_url.arn }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ledger_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "ledger-svc"
        }
      }
    },
    merge(local.collector, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ledger_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "otel-collector"
        }
      }
    }),
    merge(local.fis_sidecar, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ledger_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "ssm-agent"
        }
      }
    }),
  ])
  tags = { "recoverable:component" = "ledger-svc" }
}

resource "aws_ecs_service" "ledger_svc" {
  name                  = "recoverable-ledger-svc"
  cluster               = aws_ecs_cluster.demo.id
  task_definition       = aws_ecs_task_definition.ledger_svc.arn
  desired_count         = 2
  launch_type           = "FARGATE"
  propagate_tags        = "SERVICE"
  wait_for_steady_state = true
  force_new_deployment  = true
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.ledger_svc.id]
    assign_public_ip = true
  }
  service_registries {
    registry_arn = aws_service_discovery_service.ledger_svc.arn
  }
  # Sidecar IAM is listed so destroy stops the tasks before revoking the
  # permissions their sidecars need to deregister from SSM.
  # The route table association is listed because `make demo-up` applies this
  # service with -target before the full apply: tasks in public subnets reach
  # SSM and ECR only through the internet gateway, and nothing else references it.
  depends_on = [
    aws_route_table_association.public,
    aws_iam_role_policy_attachment.ledger_svc_execution,
    aws_iam_role_policy.ledger_svc_secrets,
    aws_iam_role_policy_attachment.ledger_svc_fis_sidecar,
    aws_iam_role_policy_attachment.fis_managed_instance_core,
    aws_iam_role_policy.fis_managed_instance_cleanup,
  ]
  tags = { "recoverable:component" = "ledger-svc" }
}

# The card network is a separate third-party component. Only payments can call it.
resource "aws_service_discovery_service" "card_network" {
  name          = "card-network"
  force_destroy = true
  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.demo.id
    routing_policy = "MULTIVALUE"
    dns_records {
      ttl  = 5
      type = "A"
    }
  }
  health_check_custom_config {
    failure_threshold = 1
  }
  tags = { "recoverable:component" = "card-network", "recoverable:third-party" = "true" }
}

resource "aws_security_group" "card_network" {
  name_prefix = "recoverable-card-network-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port       = local.service_port
    to_port         = local.service_port
    protocol        = "tcp"
    security_groups = [aws_security_group.payments_svc.id]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = { "recoverable:component" = "card-network", "recoverable:third-party" = "true" }
}

resource "aws_ssm_parameter" "card_network_mode" {
  name  = "/recoverable/card-network/mode"
  type  = "String"
  value = "ok"
  lifecycle {
    ignore_changes = [value]
  }
  tags = { "recoverable:component" = "card-network", "recoverable:third-party" = "true" }
}

resource "aws_ecr_repository" "card_network" {
  name         = "recoverable-card-network"
  force_delete = true
  tags         = { "recoverable:component" = "card-network", "recoverable:third-party" = "true" }
}

resource "aws_cloudwatch_log_group" "card_network" {
  name              = "/recoverable/card-network"
  retention_in_days = 7
}

resource "aws_iam_role" "card_network_task" {
  name_prefix        = "recoverable-card-task-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

data "aws_iam_policy_document" "card_network_switch" {
  statement {
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.card_network_mode.arn]
  }
}

resource "aws_iam_role_policy" "card_network_switch" {
  name   = "read-card-network-switch"
  role   = aws_iam_role.card_network_task.id
  policy = data.aws_iam_policy_document.card_network_switch.json
}

resource "aws_iam_role_policy_attachment" "card_network_fis_sidecar" {
  role       = aws_iam_role.card_network_task.name
  policy_arn = aws_iam_policy.fis_sidecar.arn
}

resource "aws_ecs_task_definition" "card_network" {
  family                   = "recoverable-card-network"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.card_network_task.arn
  enable_fault_injection   = true
  pid_mode                 = "task"
  container_definitions = jsonencode([
    {
      name         = "card-network"
      image        = "${aws_ecr_repository.card_network.repository_url}:latest"
      essential    = true
      portMappings = [{ containerPort = local.service_port, protocol = "tcp" }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.card_network.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "card-network"
        }
      }
    },
    merge(local.collector, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.card_network.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "otel-collector"
        }
      }
    }),
    merge(local.fis_sidecar, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.card_network.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "ssm-agent"
        }
      }
    }),
  ])
  tags = { "recoverable:component" = "card-network", "recoverable:third-party" = "true" }
}

resource "aws_ecs_service" "card_network" {
  name                  = "recoverable-card-network"
  cluster               = aws_ecs_cluster.demo.id
  task_definition       = aws_ecs_task_definition.card_network.arn
  desired_count         = 1
  launch_type           = "FARGATE"
  propagate_tags        = "SERVICE"
  wait_for_steady_state = true
  force_new_deployment  = true
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.card_network.id]
    assign_public_ip = true
  }
  service_registries {
    registry_arn = aws_service_discovery_service.card_network.arn
  }
  depends_on = [
    aws_iam_role_policy_attachment.execution,
    aws_iam_role_policy.card_network_switch,
    aws_iam_role_policy_attachment.card_network_fis_sidecar,
    aws_iam_role_policy_attachment.fis_managed_instance_core,
    aws_iam_role_policy.fis_managed_instance_cleanup,
  ]
  tags = { "recoverable:component" = "card-network", "recoverable:third-party" = "true" }
}
