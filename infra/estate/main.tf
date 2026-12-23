terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  backend "s3" {}
}

provider "aws" {
  region = "us-east-1"
  default_tags {
    tags = {
      "recoverable:demo"      = "true"
      "recoverable:component" = "_platform"
    }
  }
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_iam_policy_document" "task_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_vpc" "demo" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_internet_gateway" "demo" {
  vpc_id = aws_vpc.demo.id
}

resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.demo.id
  cidr_block              = cidrsubnet(aws_vpc.demo.cidr_block, 8, count.index)
  availability_zone       = data.aws_availability_zones.available.names[count.index]
  map_public_ip_on_launch = true
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.demo.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.demo.id
  }
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_security_group" "alb" {
  name_prefix = "recoverable-alb-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "api" {
  name_prefix = "recoverable-api-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port       = 8080
    to_port         = 8080
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = { "recoverable:component" = "api" }
}

resource "aws_lb" "demo" {
  name               = "recoverable-demo"
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb.id]
  subnets            = aws_subnet.public[*].id
}

resource "aws_lb_target_group" "api" {
  name        = "recoverable-api"
  port        = 8080
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.demo.id
  health_check {
    path = "/health"
  }
  tags = { "recoverable:component" = "api" }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.demo.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

resource "aws_ecr_repository" "api" {
  name         = "recoverable-api"
  force_delete = true
  tags         = { "recoverable:component" = "api" }
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/recoverable/api"
  retention_in_days = 7
}

resource "aws_iam_role" "execution" {
  name_prefix        = "recoverable-ecs-execution-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role" "api_task" {
  name_prefix        = "recoverable-api-task-"
  assume_role_policy = data.aws_iam_policy_document.task_assume.json
}

resource "aws_iam_role_policy_attachment" "api_fis_sidecar" {
  role       = aws_iam_role.api_task.name
  policy_arn = aws_iam_policy.fis_sidecar.arn
}

resource "aws_ecs_cluster" "demo" {
  name = "recoverable-demo"
}

resource "aws_ecs_task_definition" "api" {
  family                   = "recoverable-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.api_task.arn
  enable_fault_injection   = true
  pid_mode                 = "task"
  container_definitions = jsonencode([
    {
      name         = "api"
      image        = "${aws_ecr_repository.api.repository_url}:latest"
      essential    = true
      portMappings = [{ containerPort = 8080, protocol = "tcp" }]
      environment = [
        { name = "PAYMENTS_URL", value = "http://${aws_service_discovery_service.payments_svc.name}.${aws_service_discovery_private_dns_namespace.demo.name}:${local.service_port}" },
        { name = "LEDGER_URL", value = "http://${aws_service_discovery_service.ledger_svc.name}.${aws_service_discovery_private_dns_namespace.demo.name}:${local.service_port}" },
        { name = "CONFIG_URL", value = "http://${aws_service_discovery_service.config_svc.name}.${aws_service_discovery_private_dns_namespace.demo.name}:${local.service_port}" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.api.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "api"
        }
      }
    },
    merge(local.collector, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.api.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "otel-collector"
        }
      }
    }),
    merge(local.fis_sidecar, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.api.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "ssm-agent"
        }
      }
    }),
  ])
  tags = { "recoverable:component" = "api" }
}

resource "aws_ecs_service" "api" {
  name                              = "recoverable-api"
  cluster                           = aws_ecs_cluster.demo.id
  task_definition                   = aws_ecs_task_definition.api.arn
  desired_count                     = 2
  launch_type                       = "FARGATE"
  propagate_tags                    = "SERVICE"
  wait_for_steady_state             = true
  force_new_deployment              = true
  health_check_grace_period_seconds = 60
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.api.id]
    assign_public_ip = true
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8080
  }
  # Sidecar IAM is listed so destroy stops the tasks before revoking the
  # permissions their sidecars need to deregister from SSM.
  depends_on = [
    aws_lb_listener.http,
    aws_iam_role_policy_attachment.execution,
    aws_iam_role_policy_attachment.api_fis_sidecar,
    aws_iam_role_policy_attachment.fis_managed_instance_core,
    aws_iam_role_policy.fis_managed_instance_cleanup,
  ]
  tags = { "recoverable:component" = "api", "recoverable:entry-point" = "true" }
}

output "alb_url" {
  value = "http://${aws_lb.demo.dns_name}/health"
}

output "api_url" {
  value = "http://${aws_lb.demo.dns_name}"
}

output "api_repository_url" {
  value = aws_ecr_repository.api.repository_url
}

output "payments_svc_repository_url" {
  value = aws_ecr_repository.payments_svc.repository_url
}

output "ledger_svc_repository_url" {
  value = aws_ecr_repository.ledger_svc.repository_url
}

output "card_network_repository_url" {
  value = aws_ecr_repository.card_network.repository_url
}
