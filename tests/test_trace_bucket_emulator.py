"""Optional provider integration: run against a disposable Moto S3 endpoint."""

import os
import subprocess

import boto3
import pytest

from tests.support.sample_app import REPO_ROOT


@pytest.mark.skipif(not os.environ.get("RECOVERABLE_S3_TEST_ENDPOINT"), reason="requires disposable Moto S3 endpoint")
@pytest.mark.covers("1.9:AC-4")
def test_force_destroy_removes_unmanaged_trace_object(tmp_path):
    endpoint = os.environ["RECOVERABLE_S3_TEST_ENDPOINT"]
    source = (REPO_ROOT / "infra/estate/tracing.tf").read_text()
    bucket_block = source[
        source.index('resource "aws_s3_bucket" "traces"') : source.index(
            '\nresource "aws_s3_bucket_public_access_block"'
        )
    ]
    config = """
terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "5.100.0" }
  }
}
provider "aws" {
  region = "us-east-1"
  access_key = "testing"
  secret_key = "testing"
  skip_credentials_validation = true
  skip_requesting_account_id = true
  skip_metadata_api_check = true
  s3_use_path_style = true
  endpoints { s3 = "%s" }
}
%s
output "bucket" { value = aws_s3_bucket.traces.id }
""" % (endpoint, bucket_block)  # noqa: UP031 - HCL is all braces; `%` keeps them single
    (tmp_path / "main.tf").write_text(config)
    (tmp_path / ".terraform").symlink_to(REPO_ROOT / "infra/estate/.terraform", target_is_directory=True)
    (tmp_path / ".terraform.lock.hcl").write_bytes((REPO_ROOT / "infra/estate/.terraform.lock.hcl").read_bytes())

    def terraform(*args):
        return subprocess.run(["terraform", f"-chdir={tmp_path}", *args], check=True, capture_output=True, text=True)

    terraform("apply", "-auto-approve", "-input=false")
    bucket = terraform("output", "-raw", "bucket").stdout.strip()
    client = boto3.client(
        "s3",
        region_name="us-east-1",
        endpoint_url=endpoint,
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    client.put_object(Bucket=bucket, Key="traces/example.json", Body=b"{}")
    assert client.list_objects_v2(Bucket=bucket)["KeyCount"] == 1
    terraform("destroy", "-auto-approve", "-input=false")
    assert bucket not in [item["Name"] for item in client.list_buckets()["Buckets"]]
