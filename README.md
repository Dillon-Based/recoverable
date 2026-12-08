# Recoverable

A minimal, disposable API estate and a continuous health probe.

## Prerequisites

Install Terraform >= 1.5, AWS CLI, Docker with a running daemon, and Python 3.12 with `uv`. Configure AWS credentials with permission to manage the resources in the Terraform configurations. All resources are pinned to `us-east-1`. The estate creates billable AWS resources; remove it when finished.

## Bootstrap (manual, persistent)

Choose a globally unique S3 bucket name. Bootstrap has local Terraform state: keep `infra/bootstrap/terraform.tfstate` and its backups secure and backed up outside version control. Do not delete or lose this state.

```sh
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap apply -var='state_bucket_name=YOUR_UNIQUE_BUCKET'
export RECOVERABLE_STATE_BUCKET=YOUR_UNIQUE_BUCKET
```

The bucket is versioned, encrypted, blocks public access and has Terraform `prevent_destroy`. Estate state uses `recoverable/estate.tfstate` in this bucket. Do not run bootstrap destroy as part of estate cleanup. Use a separate bucket or state key for each independently managed estate; this demo uses fixed AWS resource names and is intended for one estate per account.

## Run and remove the estate

```sh
make demo-up
uv sync --locked
uv run recoverable probe http://ALB-DNS-NAME/health
# Ctrl-C stops the probe.
make demo-down
```

`demo-up` prints the target URL after the ECS service reaches steady state. It initializes the S3 backend, creates ECR, builds an AMD64 image and pushes it, then applies the remaining resources. Repeat it to deploy a new image. `demo-down` destroys only the estate, including ECR images; the bootstrap bucket and its state remain. Both commands require `RECOVERABLE_STATE_BUCKET` and AWS credentials. Verify removal in AWS after teardown. Do not run multiple operators against the same state concurrently.

## Local checks

`make ci-local` runs the credential-free checks; gitleaks runs locally when installed. `make test-live` is reserved for operator-run live tests. Terraform formatting and validation can be checked with `terraform fmt -check -recursive` and `terraform validate` in each initialized layer.
