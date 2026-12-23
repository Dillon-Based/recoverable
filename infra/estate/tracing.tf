# Disposable trace evidence. The bucket and its access policy are platform resources.
resource "aws_s3_bucket" "traces" {
  bucket_prefix = "recoverable-traces-"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "traces" {
  bucket                  = aws_s3_bucket.traces.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_iam_policy_document" "trace_export" {
  statement {
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.traces.arn}/*"]
  }
}

resource "aws_iam_policy" "trace_export" {
  name_prefix = "recoverable-trace-export-"
  policy      = data.aws_iam_policy_document.trace_export.json
}

resource "aws_iam_role_policy_attachment" "trace_export" {
  for_each = {
    api          = aws_iam_role.api_task.name
    payments_svc = aws_iam_role.payments_svc_task.name
    ledger_svc   = aws_iam_role.ledger_svc_task.name
    card_network = aws_iam_role.card_network_task.name
    config_svc   = aws_iam_role.config_svc_task.name
  }
  role       = each.value
  policy_arn = aws_iam_policy.trace_export.arn
}

locals {
  collector_config = yamlencode({
    receivers  = { otlp = { protocols = { http = { endpoint = "127.0.0.1:4318" } } } }
    processors = { batch = { timeout = "5s" } }
    exporters = { awss3 = {
      s3uploader = { region = "us-east-1", s3_bucket = aws_s3_bucket.traces.id, s3_prefix = "traces", s3_partition_format = "year=%Y/month=%m/day=%d/hour=%H/minute=%M", s3_partition_timezone = "UTC" }
      marshaler  = "otlp_json"
    } }
    service = { pipelines = { traces = { receivers = ["otlp"], processors = ["batch"], exporters = ["awss3"] } } }
  })
  collector = {
    name      = "otel-collector"
    image     = "otel/opentelemetry-collector-contrib:0.140.0"
    essential = false
    command   = ["--config=env:OTEL_CONFIG"]
    environment = [
      { name = "OTEL_CONFIG", value = local.collector_config },
      { name = "TZ", value = "UTC" },
    ]
  }
}

output "trace_bucket_name" {
  value = aws_s3_bucket.traces.id
}
