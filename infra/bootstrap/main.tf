terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
  # Every taggable bootstrap resource. Never recoverable:demo: that marks what
  # `make demo-down` removes and what an Experiment may touch.
  default_tags {
    tags = { "recoverable:layer" = "bootstrap" }
  }
}

variable "state_bucket_name" {
  description = "Globally unique name for the persistent Terraform state bucket."
  type        = string
}

resource "aws_s3_bucket" "state" {
  bucket = var.state_bucket_name
  tags   = { "recoverable:layer" = "bootstrap" }
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

output "state_bucket_name" {
  value = aws_s3_bucket.state.id
}
