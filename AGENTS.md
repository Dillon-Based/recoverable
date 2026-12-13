# Agent notes

Gotchas this repo has hit. Commands, layout and conventions live in `README.md`, `docs/operator-guide.md`, `tests/README.md`, `Makefile` and `GLOSSARY.md`.

## Live AWS runs

The operator runs `make demo-up`, `make test-live` and `make demo-down`, because they need an interactive `aws login` and the estate is billable. Hand over the exact commands, starting with the `cd` into the checkout that holds the branch under test.

- **One estate per session:** most of the time is creating and deleting Multi-AZ RDS (about 15 min up, 10 min down). Redeploying is incremental. Keep one estate up for a working session: `make demo-up` once at the start, `make demo-up` again after each story (it applies only what changed and pushes new images), that story's live checks, then a single `make demo-down` at the end of the session. That teardown also checks each story's teardown criterion. Group stories whose acceptance needs the deployed estate into the same session, and verify the rest without AWS. Tear down before stopping for the day, since the estate bills by the hour.
- **Checkout:** every checkout and worktree shares one Terraform state (`recoverable/estate.tfstate` in the bootstrap bucket). `make demo-up` deploys whatever code is in the current directory and replaces the estate from any other checkout. A live run that selects 0 tests ran in a checkout without the branch's live tests.
- **Credentials for Terraform:** the pinned AWS provider (5.100) cannot read `aws login` credentials; it falls through to EC2 instance metadata (IMDS) and fails with `No valid credential sources found`. `aws login` keys also last only 15 minutes: the CLI and boto3 refresh them from the login cache, but an exported copy cannot refresh. The operator's `~/.aws/config` has a `recoverable-terraform` profile whose `credential_process` runs `aws configure export-credentials --profile default`, so the provider refreshes its own keys mid-apply (`docs/operator-guide.md`, "AWS credentials"). Hand over this login block, and never one that `eval`s `export-credentials` into the shell:

  ```sh
  unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CREDENTIAL_EXPIRATION
  aws login --profile default            # aws login writes to $AWS_PROFILE, so name it
  export AWS_PROFILE=recoverable-terraform
  aws sts get-caller-identity            # must print the role ARN before any make target
  ```

  Raw `terraform` commands then need nothing more: `terraform -chdir=infra/estate output -raw api_url`. `make demo`, `demo-up`, `demo-down` and `discover` source `scripts/aws-creds.sh`, which uses the profile when it exists (falling back to a fresh export per Terraform call) and refuses to start while `AWS_CREDENTIAL_EXPIRATION` shows exported keys.

- **Expired exports:** exported keys outlive their 15-minute session and override `aws login`, so every call fails with `ExpiredToken` or `Credentials were refreshed, but the refreshed credentials are still expired`. Run the login block above, which starts with the `unset`.

- **`errored.tfstate` after a failed apply:** when keys expire during an apply, Terraform cannot write state to S3 and saves `infra/estate/errored.tfstate` in the checkout that ran it. Running `make demo-up` again before pushing it re-creates resources that already exist (`DBInstanceAlreadyExists`). Before pushing, compare it with `terraform state pull`: same `lineage`, a serial at least as high, and no resource present only in S3. Also list resources whose instance has `"status": "tainted"`: a create whose wait failed is tainted even when the resource finished, and pushing it makes the next apply destroy and re-create it (for RDS, another 20 minutes). Then push, untaint what is healthy, and check the plan replaces nothing:

  ```sh
  terraform -chdir=infra/estate state push errored.tfstate     # -force only when serials match and the file is a strict superset
  terraform -chdir=infra/estate untaint aws_db_instance.postgres   # only if `available` in RDS
  terraform -chdir=infra/estate plan | grep -E 'must be replaced|will be destroyed'   # expect nothing
  ```

## AWS skills and MCP tools

When these are installed, load the matching skill before working on that part of the estate. Use the documentation tools to check AWS behaviour against current docs rather than memory.

- **Sign-in and credential errors:** `signing-in-to-aws`.
- **ECS/Fargate tasks, services and ECR images:** `aws-containers`.
- **RDS `postgres` and ElastiCache `redis`:** `aws-database`.
- **Task roles, the bootstrap OIDC roles and policy conditions (AD-12):** `aws-iam`; for wider security review, `aws-security`.
- **VPC, subnets, security groups and the ALB:** `aws-networking`.
- **Why a live check or Experiment failed:** `aws-investigation` traces the evidence already in the account; `aws-observability` covers CloudWatch logs and metrics (each service logs to `/recoverable/<component>`).
- **Cost and leftover billable resources:** `aws-billing-and-cost-management`.
- **AWS docs:** the `aws-mcp` server's `search_documentation` and `read_documentation`. The FIS ECS task actions and SSM-agent sidecar (`infra/estate/fis-ssm-sidecar.sh`) follow https://docs.aws.amazon.com/fis/latest/userguide/ecs-task-actions.html.
- **Live state:** the `aws-mcp` server's `run_script` (boto3), used read-only: describe services, list managed instances, read logs. Make every change to the estate through Terraform and the `make` targets, so the shared state stays the single source of truth.

## Planning artifacts and worktrees

- **Planning files:** `_bmad/` and `_bmad-output/` are gitignored and exist only in the main checkout (`~/Code/recoverable`). A worktree has no copy. Ticket plans belong at their `_bmad-output/...` path in the main checkout. A session that cannot write there writes the plan to the same relative path in its worktree and gives the user the `cp` command to move it back.
- **BMad in a worktree:** Before invoking a BMad skill, check the main checkout for `_bmad/` and the active initiative under `_bmad-output/`. If they exist but are missing locally, link the worktree's `_bmad` to the main checkout's `_bmad`, and copy the active initiative into the worktree's `_bmad-output/`. Do this before running the skill renderer or ticket lookup, which resolve paths from the worktree. Preserve any existing local artifacts; never overwrite a worktree plan with the main checkout's copy. If the installation is absent from both checkouts, follow the skill's setup instructions.
- **`uv` in a sandbox:** If the shared `uv` cache is not writable, set `UV_CACHE_DIR` to a writable temporary directory for the command. If a required dependency download fails because network access is restricted, request the appropriate network escalation and retry when the skill's instructions permit it; don't treat a DNS failure as a missing project setup.
- **Story branches:** start each story from `main`, then confirm with `git log main` that the stories in its `after` list are merged. A worktree created for one task can predate stories merged since.
