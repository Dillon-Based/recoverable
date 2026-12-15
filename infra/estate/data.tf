# Data tier: Multi-AZ RDS `postgres` (written by ledger-svc) and single-node
# ElastiCache `redis` (payments-svc idempotency). Both live in private subnets
# with no route to the internet.

resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.demo.id
  cidr_block        = cidrsubnet(aws_vpc.demo.cidr_block, 8, count.index + 10)
  availability_zone = data.aws_availability_zones.available.names[count.index]
}

# --- postgres ------------------------------------------------------------------

resource "random_password" "postgres" {
  length  = 32
  special = false # keeps the DSN a valid URL without escaping
}

resource "aws_db_subnet_group" "postgres" {
  name_prefix = "recoverable-postgres-"
  subnet_ids  = aws_subnet.private[*].id
  tags        = { "recoverable:component" = "postgres" }
}

# Admits 5432 from the VPC CIDR rather than from service security groups, so
# no SG reference reveals which Components talk to postgres.
resource "aws_security_group" "postgres" {
  name_prefix = "recoverable-postgres-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = [aws_vpc.demo.cidr_block]
  }
  tags = { "recoverable:component" = "postgres" }
}

resource "aws_db_instance" "postgres" {
  identifier              = "recoverable-postgres"
  engine                  = "postgres"
  engine_version          = "16"
  instance_class          = "db.t4g.micro"
  allocated_storage       = 20
  storage_type            = "gp3"
  storage_encrypted       = true
  db_name                 = "ledger"
  username                = "recoverable"
  password                = random_password.postgres.result
  multi_az                = true
  publicly_accessible     = false
  db_subnet_group_name    = aws_db_subnet_group.postgres.name
  vpc_security_group_ids  = [aws_security_group.postgres.id]
  backup_retention_period = 0
  skip_final_snapshot     = true
  deletion_protection     = false
  apply_immediately       = true
  tags                    = { "recoverable:component" = "postgres" }
}

# SecureString under the AWS-managed key (alias/aws/ssm). RDS PG16 forces SSL.
resource "aws_ssm_parameter" "database_url" {
  name  = "/recoverable/postgres/database-url"
  type  = "SecureString"
  value = "postgresql://${aws_db_instance.postgres.username}:${random_password.postgres.result}@${aws_db_instance.postgres.address}:${aws_db_instance.postgres.port}/${aws_db_instance.postgres.db_name}?sslmode=require"
  tags  = { "recoverable:component" = "postgres" }
}

# --- redis ---------------------------------------------------------------------

resource "aws_elasticache_subnet_group" "redis" {
  name       = "recoverable-redis"
  subnet_ids = aws_subnet.private[*].id
  tags       = { "recoverable:component" = "redis" }
}

resource "aws_security_group" "redis" {
  name_prefix = "recoverable-redis-"
  vpc_id      = aws_vpc.demo.id
  ingress {
    from_port       = 6379
    to_port         = 6379
    protocol        = "tcp"
    security_groups = [aws_security_group.payments_svc.id]
  }
  tags = { "recoverable:component" = "redis" }
}

resource "aws_elasticache_cluster" "redis" {
  cluster_id           = "recoverable-redis"
  engine               = "redis"
  engine_version       = "7.1"
  node_type            = "cache.t4g.micro"
  num_cache_nodes      = 1
  parameter_group_name = "default.redis7"
  port                 = 6379
  subnet_group_name    = aws_elasticache_subnet_group.redis.name
  security_group_ids   = [aws_security_group.redis.id]
  apply_immediately    = true
  tags                 = { "recoverable:component" = "redis" }
}

output "data_peer_components" {
  value = [
    { address = aws_db_instance.postgres.address, component = "postgres" },
    { address = aws_elasticache_cluster.redis.cache_nodes[0].address, component = "redis" },
  ]
}
