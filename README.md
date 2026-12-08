# Recoverable

A minimal, disposable payments estate and a continuous health probe.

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

`demo-up` prints the health URL after the ECS services reach steady state. It initializes the S3 backend, creates the three ECR repositories, builds an AMD64 image per service from `sample-app/Dockerfile` (`--build-arg SERVICE=api|payments-svc|ledger-svc`) and pushes it, applies the remaining resources, then force-redeploys all three services. The first run takes roughly 15-20 minutes, mostly the Multi-AZ RDS instance. Repeat it to deploy new images. `demo-down` destroys only the estate, including RDS (no final snapshot), ElastiCache, the SSM parameter and all ECR images; the bootstrap bucket and its state remain. Both commands require `RECOVERABLE_STATE_BUCKET` and AWS credentials. Verify removal in AWS after teardown. Do not run multiple operators against the same state concurrently.

## The payment path

```text
ALB -> api -> payments-svc -> ledger-svc -> postgres (RDS, Multi-AZ)
                  |  |
                  |  `--> redis (ElastiCache, single node): Idempotency-Key dedup
                  `-----> postgres, directly: daily-limit read (undeclared)
```

```sh
API=$(terraform -chdir=infra/estate output -raw api_url)
curl -s -X POST "$API/payments" -H 'Idempotency-Key: demo-1' \
  -d '{"from_account":"acct-a","to_account":"acct-b","amount_cents":1250}'
curl -s "$API/payments/PAYMENT_ID"
RECOVERABLE_LIVE=1 uv run pytest -m live   # posts a payment through the ALB and reads it back
```

- `POST /payments` needs `from_account`, `to_account`, a positive integer `amount_cents` and an `Idempotency-Key` header; it returns 201 with `payment_id`. Repeating the key returns the same body without a second row. Invalid input is 400. `GET /payments/{id}` returns the row `ledger-svc` reads from `postgres`, or 404.
- `redis` down is 503 with nothing recorded; there is no fallback. `ledger-svc` or `postgres` down is 503; `payments-svc` unreachable is 502.
- Services find each other through the Cloud Map namespace `recoverable.local`. `ledger-svc` gets the DSN as an ECS secret from the SSM SecureString `/recoverable/postgres/database-url` (a generated password under the AWS-managed key; nothing secret is in the repository).
- Planted hidden coupling: `payments-svc` also reads `postgres` directly for a daily-limit check (sum of the payer's last 24 h; over 10,000,000 cents is 422). It fetches the DSN by name at startup; no Terraform reference ties it to `postgres`, and the `postgres` security group admits the VPC CIDR rather than service groups. `tests/test_estate_terraform.py` keeps it that way.

## FIS sidecar

The `api`, `payments-svc` and `ledger-svc` task definitions carry the AWS FIS SSM-agent sidecar (container `amazon-ssm-agent`, script `infra/estate/fis-ssm-sidecar.sh`, from the [FIS ECS task-action docs](https://docs.aws.amazon.com/fis/latest/userguide/ecs-task-actions.html)) and set `enableFaultInjection` and `pidMode: task`. Each task registers itself as an SSM managed instance tagged with its `ECS_TASK_ARN` and deregisters when it stops. Check with:

```sh
aws ssm describe-instance-information --region us-east-1 --filters Key=tag-key,Values=ECS_TASK_ARN
```

FIS experiment templates are not part of the estate yet.

## Local checks

`make ci-local` runs the credential-free checks; gitleaks runs locally when installed. `make test-live` is reserved for operator-run live tests. Terraform formatting and validation can be checked with `terraform fmt -check -recursive` and `terraform validate` in each initialized layer.
