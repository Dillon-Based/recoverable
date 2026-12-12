# config-svc exists only on the example/config-svc branch (AD-14): the pull
# request that shows the Resilience Check a new dependency behind api.
# api reaches it through the service-discovery name in its task definition.

resource "aws_service_discovery_service" "config_svc" {
  name          = "config-svc"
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
  tags = { "recoverable:component" = "config-svc" }
}

resource "aws_security_group" "config_svc" {
  name_prefix = "recoverable-config-svc-"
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
  tags = { "recoverable:component" = "config-svc" }
}

resource "aws_ecr_repository" "config_svc" {
  name         = "recoverable-config-svc"
  force_delete = true
  tags         = { "recoverable:component" = "config-svc" }
}

resource "aws_cloudwatch_log_group" "config_svc" {
  name              = "/recoverable/config-svc"
  retention_in_days = 7
}

resource "aws_iam_role" "config_svc_task" {
  name_prefix        = "recoverable-config-task-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

resource "aws_iam_role_policy_attachment" "config_svc_fis_sidecar" {
  role       = aws_iam_role.config_svc_task.name
  policy_arn = aws_iam_policy.fis_sidecar.arn
}

resource "aws_ecs_task_definition" "config_svc" {
  family                   = "recoverable-config-svc"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.config_svc_task.arn
  enable_fault_injection   = true
  pid_mode                 = "task"
  container_definitions = jsonencode([
    {
      name         = "config-svc"
      image        = "${aws_ecr_repository.config_svc.repository_url}:latest"
      essential    = true
      portMappings = [{ containerPort = local.service_port, protocol = "tcp" }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.config_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "config-svc"
        }
      }
    },
    merge(local.collector, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.config_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "otel-collector"
        }
      }
    }),
    merge(local.fis_sidecar, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.config_svc.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "ssm-agent"
        }
      }
    }),
  ])
  tags = { "recoverable:component" = "config-svc" }
}

resource "aws_ecs_service" "config_svc" {
  name                  = "recoverable-config-svc"
  cluster               = aws_ecs_cluster.demo.id
  task_definition       = aws_ecs_task_definition.config_svc.arn
  desired_count         = 1
  launch_type           = "FARGATE"
  propagate_tags        = "SERVICE"
  wait_for_steady_state = true
  force_new_deployment  = true
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.config_svc.id]
    assign_public_ip = true
  }
  service_registries {
    registry_arn = aws_service_discovery_service.config_svc.arn
  }
  depends_on = [
    aws_iam_role_policy_attachment.execution,
    aws_iam_role_policy_attachment.config_svc_fis_sidecar,
    aws_iam_role_policy_attachment.fis_managed_instance_core,
    aws_iam_role_policy.fis_managed_instance_cleanup,
  ]
  tags = { "recoverable:component" = "config-svc" }
}
