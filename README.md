# Recoverable

Recoverable is a minimal, disposable payments estate with a tool that discovers what each Business Service depends on and writes a Runbook for it. It then injects real faults (Experiments) into the running estate and records how long each service stayed disrupted as evidence in an append-only ledger. A pull request that changes the infrastructure gets a Resilience Check comment showing the Runbook Diffs, Untested Dependencies and new Concentration Risks it would cause.

```mermaid
flowchart LR
    D[Discover<br/>Components and Dependencies] --> R[Runbook<br/>per Business Service]
    R --> E[Experiment<br/>inject a fault]
    E --> L[Evidence<br/>ledger record]
    L --> C[PR check<br/>Resilience Check comment]
    C -.->|the next change| D
    L -.->|status and Coverage| R
```

**How this was built.** The project was built with AI-assisted tools: Claude Code wrote the code and tests, working story by story under the BMad method under a person's direction, with the live AWS steps run by the operator.

- [Dashboard](https://dillon-based.github.io/recoverable/) and [report](https://dillon-based.github.io/recoverable/report/): the latest build from `main`, published by `pages.yml` ([setup](docs/ci.md#pagesyml-the-published-site)).
- [Sample Runbook](runbooks/make-a-payment.md): the generated Runbook for the Make a payment Business Service.
- Control Map: the Controls each record type evidences, in [NIST CSF 2.0](controls/nist-csf-2.0.yaml), [DORA](controls/dora.yaml) and [PRA/FCA](controls/pra-fca.yaml).

The sections below are for the operator who runs the estate.

## Prerequisites

Install Terraform >= 1.5, AWS CLI, Docker with a running daemon, and Python 3.12 with `uv`. Configure AWS credentials with permission to manage the resources in the Terraform configurations. All resources are pinned to `us-east-1`. The estate creates billable AWS resources; remove it when finished. The Resilience Check and its tests also need Conftest 0.71.1 on PATH (`brew install conftest`, or the pinned release from the Conftest GitHub releases); `make policy-test` runs the Policies' own tests.

### AWS credentials

Sign in with `aws login`. Its keys last 15 minutes; the AWS CLI and boto3 refresh them from the login cache for up to 12 hours, but the pinned Terraform AWS provider (5.100) cannot read that cache. Add this profile to `~/.aws/config` once, so Terraform gets the same refreshing keys through `credential_process`:

```ini
[profile recoverable-terraform]
region = us-east-1
credential_process = aws configure export-credentials --profile default --format process
```

Then, in each terminal:

```sh
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CREDENTIAL_EXPIRATION
aws login --profile default            # always name it: aws login writes to $AWS_PROFILE
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity            # prints the role ARN
```

Exporting the profile name is safe: it never goes stale, so the CLI, boto3, raw `terraform` commands and the `make` targets all refresh mid-run, including the 15-20 minute Multi-AZ RDS wait of a first `make demo-up`. Never `eval "$(aws configure export-credentials --format env)"` into the shell: the exported keys expire 15 minutes later, override `aws login` for every tool, and a first `make demo-up` dies partway with an `errored.tfstate`. `make demo`, `demo-up`, `demo-down` and `discover` refuse to start while such keys are exported. Without the profile they still give each Terraform call a fresh export, but one call that waits on RDS can outlive it.

## Bootstrap (manual, persistent)

Bootstrap holds what outlives the estate: the state bucket, two GitHub Actions roles, a budget alert and the `us-east-1` Resource Explorer index. All are tagged `recoverable:layer = bootstrap`, so `make demo-down` and the teardown check leave them alone.

Choose a globally unique S3 bucket name (reuse it if the bucket already exists). Bootstrap has local Terraform state that lives only in the main checkout: keep `infra/bootstrap/terraform.tfstate` and its backups secure and backed up outside version control. Do not delete or lose this state.

Create the `experiments` GitHub environment **before** applying (see [the checklist](docs/ci-secrets-checklist.md#aws-identity)): `recoverable-experiment` trusts any run in that environment, so its `main`-only deployment rule is what keeps other branches out.

The account must already have the GitHub OIDC provider (`token.actions.githubusercontent.com`). Bootstrap only reads it, because other projects sign in through it.

```sh
cd PATH_TO_CHECKOUT_TO_APPLY      # the branch under test before merge, main after
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity
export RECOVERABLE_STATE_BUCKET=YOUR_UNIQUE_BUCKET
export TF_VAR_state_bucket_name="$RECOVERABLE_STATE_BUCKET"
export TF_VAR_budget_email=YOU@EXAMPLE.COM        # never commit it
STATE="$HOME/Code/recoverable/infra/bootstrap/terraform.tfstate"   # main checkout
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap plan -state="$STATE"
terraform -chdir=infra/bootstrap apply -state="$STATE"
```

Always pass `-state`: a worktree has no state of its own, so without it Terraform tries to create everything again. Read the plan first. Adding the identities to an existing bucket is 7 to add and 0 to destroy. Until the branch is merged, do not apply bootstrap from `main`, which would destroy what the branch added.

The budget covers the whole account: 50 USD a month by default (`-var=budget_limit_usd=N` to change it), with email at 80% forecast and 100% actual spend.

### Check the applied layer

```sh
uv run python scripts/simulate_iam.py   # IAM simulator; evidence in test-results/iam-simulation.json
RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_iam_live.py   # the same rows as a test; needs no estate
```

Resource Explorer: in the console, in `us-east-1`, create an SQS queue named `recoverable-console-check`. Then search until it appears (a new index can take hours to fill), and delete the queue:

```sh
aws resource-explorer-2 search --region us-east-1 --query-string 'service:sqs' \
  --query 'Resources[].Arn' --output text
```

Search by service: a hyphenated name is split into words, so searching for it also matches everything named `recoverable`. The index can still list resources for a while after they are deleted.

After a later `make demo-down`, `terraform -chdir=infra/bootstrap plan -state="$STATE"` reports no changes.

The bucket is versioned, encrypted, blocks public access and has Terraform `prevent_destroy`. Estate state uses `recoverable/estate.tfstate` in this bucket. Do not run bootstrap destroy as part of estate cleanup. Use a separate bucket or state key for each independently managed estate; this demo uses fixed AWS resource names and is intended for one estate per account.

## Run and remove the estate

```sh
make demo-up
uv sync --locked
uv run recoverable probe http://ALB-DNS-NAME/health
# Ctrl-C stops the probe.
make demo-down
```

`demo-up` prints the health URL after the ECS services reach steady state. It initializes the S3 backend, creates the three ECR repositories, builds an AMD64 image per service from `sample-app/Dockerfile` (`--build-arg SERVICE=api|payments-svc|ledger-svc`) and pushes it, applies the remaining resources, then force-redeploys all three services. The first run takes roughly 15-20 minutes, mostly the Multi-AZ RDS instance. Repeat it to deploy new images. `demo-down` destroys only the estate, including RDS (no final snapshot), ElastiCache, the SSM parameter and all ECR images; the bootstrap bucket and its state remain. Both commands require `RECOVERABLE_STATE_BUCKET` and AWS credentials. Do not run multiple operators against the same state concurrently.

### One command for the whole loop

```sh
make demo
```

Operator only, signed in as in "AWS credentials" above, and with `RECOVERABLE_STATE_BUCKET` set (see `AGENTS.md`). The run outlasts the 15-minute `aws login` keys: Terraform refreshes through the `recoverable-terraform` profile (or, without it, gets a fresh export per call) and the Python steps refresh from the login cache. `make demo` runs, in order: the `up` steps above, 60 s of catalog Probe traffic, `make discover`, `recoverable runbooks`, `make experiment` for each target Component in `experiments.yaml` (the normal entry; never the `component:` variants such as `redis-forced-abort`), and `./scripts/build-pages.sh` (the dashboard at `site/`, the report at `site/report/`, as of now). It then checks that the run left exactly one new Discovery Record, exactly one new Experiment Record per target Component, regenerated Runbooks and a built `site/index.html` and `site/report/index.html`, and prints what to commit.

It stops at the first failing step and says which (`demo: step failed: experiment api`). It leaves the estate up, so run `make demo-down` when finished. It commits and pushes nothing. After it, run `uv run recoverable ledger-guard --base origin/main`, then commit `evidence/ledger`, `runbooks` and `state` yourself.

For trace evidence, start `make demo` from a clean checkout, then run `make demo-down` from that same checkout and commit, against the same estate. Both targets write criterion-level results to the main checkout's `_bmad-output/test-artifacts/live-verification-results.json`. Use the same `LIVE_RESULTS=path` on both commands to choose a different file. Keep the generated ledger, state and Runbook changes in the checkout until teardown. The end-to-end result stays blocked until teardown completes and the bootstrap bucket is verified.

### Teardown check

`demo-down` ends with a read-only check of `us-east-1` (`scripts/teardown_check.py`), which also runs when `terraform destroy` fails. Run it on its own with `make teardown-check`; it needs AWS credentials only. It lists:

- every resource tagged `recoverable:demo` that its owning service says still exists (the tag API also returns deleted resources, such as `INACTIVE` task definitions), and any tagged type it cannot verify;
- every network interface, Elastic IP, NAT gateway, RDS DB and cluster snapshot, ElastiCache snapshot and load balancer in the region, tagged or not, so it also reports ones unrelated to this demo.

Resources tagged `recoverable:layer = bootstrap` are ignored. The check deletes nothing, does not look in other regions and does not retry: if something is still deleting, run it again.

| Exit | Meaning |
|---|---|
| 0 | Clean |
| 1 | Something still exists; each one is listed |
| 2 | An AWS call failed (named in the output), so nothing can be concluded |

`make` reports any non-zero exit as a failed target and prints the code as `Error N`. `demo-down` returns Terraform's exit code if `destroy` failed, and the check's otherwise.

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

## FIS spike

`infra/estate/fis_spike.tf` holds the estate's one FIS experiment template: for 2 minutes it blackholes egress port 6379 on the demo-tagged `payments-svc` tasks, cutting `redis`. It runs as the role `recoverable-fis-experiment`. With exported AWS credentials and `RECOVERABLE_STATE_BUCKET` set (see `AGENTS.md`):

```sh
make demo-up             # applies the template and role
./scripts/fis_spike.sh   # about 5 minutes once the sidecar is Online
make demo-down           # at the end of the session
```

The first FIS experiment in an account creates a service-linked role, so the operator needs `iam:CreateServiceLinkedRole`.

The script waits for the task's SSM sidecar to be `Online`, posts payments once a second (`recoverable probe --payment`, 1 cent between `synthetic-` accounts) beside a control probe that reads one payment back without touching `redis`, waits for a steady baseline, runs the experiment and probes for 60 s more. Interrupting it stops the probes and the experiment. It prints the experiment id and a verdict:

- **WORKS** (exit 0): the experiment `completed`, at least 10 payment probes in a row failed during the action, the control probe was at least 95% successful in that window, and the last 10 payment probes succeeded after it.
- **NOT PROVEN** (non-zero): prints the failed conditions, the experiment's state and reasons and the SSM invocation output. Whether FIS or our setup is at fault is your call.

Logs and AWS responses are saved under `test-results/fis-spike/<run>/` (gitignored). Judge a saved run again with `uv run python scripts/fis_spike_verdict.py test-results/fis-spike/<run>`.

`infra/estate/fis_experiments.tf` adds one tagged FIS template per `adapter: fis` entry in `experiments.yaml` (stop one task, force a Postgres failover, and the redis blackhole at 4 minutes and as an 8-minute forced-abort variant). They reuse the same role and are not run by any script yet.

## Local checks

`make ci-local` runs the credential-free checks; gitleaks runs locally when installed. `make test-live` is reserved for operator-run live tests. Terraform formatting and validation can be checked with `terraform fmt -check -recursive` and `terraform validate` in each initialized layer.

Each application service runs two tasks. Cloud Map records have a five-second TTL.
Taggable resources inherit `recoverable:component=_platform`; component resources
carry their own name, and the API service has `recoverable:entry-point=true`.
The `data_peer_components` Terraform output pairs Postgres and Redis peer
addresses with Component names. Inter-service clients retry transport failures,
including incomplete response reads, once with the same request identity; HTTP
responses are not retried. A repeat request while the first payment is in flight
can return 409; retry the same key later to retrieve the recorded result.

### Operator task-loss check

From the checkout under test, bring up the estate once for the session and run
payment requests while stopping one API task. The loop records HTTP statuses;
inspect `/tmp/recoverable-task-loss.log` for the duration and extent of any blip.
Each request uses a distinct key. The operator runs the stop command.

```sh
cd /Users/dillonheffernan/.codex/worktrees/accd/recoverable
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity
make demo-up
API=$(terraform -chdir=infra/estate output -raw api_url)
RUN_ID=$(date +%s)
(for i in $(seq 1 60); do
  printf '%s ' "$(date -u +%FT%TZ)"
  curl -s -o /dev/null -w '%{http_code}\n' -X POST "$API/payments" \
    -H "Idempotency-Key: task-loss-$RUN_ID-$i" \
    -d '{"from_account":"task-loss-a","to_account":"task-loss-b","amount_cents":1}'
  sleep 1
done) > /tmp/recoverable-task-loss.log &
TASK=$(aws ecs list-tasks --region us-east-1 --cluster recoverable-demo --service-name recoverable-api --query 'taskArns[0]' --output text)
aws ecs stop-task --region us-east-1 --cluster recoverable-demo --task "$TASK" --reason 'operator task-loss check'
wait
cat /tmp/recoverable-task-loss.log
make test-live
# At the end of the shared working session:
make demo-down
```

## Service catalog validation

Run `uv run recoverable validate` from the checkout root to validate `services.yaml`, or pass a catalog path as an argument. The command checks the catalog without AWS credentials and reports invalid fields with the service ID and file name. CI runs this check independently of the test job. The balance Probe uses the public endpoint; validation does not check that endpoints are live.

The catalog does not list a Business Service's Dependencies. `uv run recoverable discover --plan PLAN.json` reads it (`--catalog PATH`, default `services.yaml`) and derives them as every Component reachable from the entry point in the plan, all critical ([ADR 0001](docs/adr/0001-dependencies-critical-by-default.md)). Two optional maps per Business Service adjust that:

- `does_not_call`: Component id to a reason. Reachability never enters that Component, so what is reachable only through it is left out too. It cannot name the entry point or a Component also in `dependencies`.
- `dependencies`: marks a reachable Component non-critical with `{critical: false, noncritical_reason: ...}`. It never adds or removes a Dependency.

`discover` writes `state/graph.json` and prints the Dependency count, the Concentration Risks, the hidden couplings and the unmapped peers. It writes nothing and exits 1 if an input is unusable, the catalog is invalid or an entry point is not in the plan.

### Observed Dependencies

Without a trace flag the graph holds only Declared Dependencies. Add one of:

- `--traces DIR` or `--traces s3://BUCKET/PREFIX`: read OTLP JSON trace exports (`*.json` under a directory; from a bucket, every object under the prefix modified since the window started, which needs AWS credentials). Also writes `state/observed.json`.
- `--observed state/observed.json`: reuse saved observations, with no traces or estate. The file is not rewritten.

Only calls whose CLIENT span starts in the 15 minutes before `--as-of` count (`--trace-window MINUTES`); the child SERVER span may start outside that window. If there are no such calls, or a Business Service's entry point made none of them, nothing is written, so an earlier `observed.json` survives. A deployed estate is never silent (`payments-svc` polls `card-network`), but `api` only calls others when it serves a request. `--traces` also needs a plan whose `data_peer_components` output is known, so a plan made from an empty state will not do.

A span's caller is its `service.name`. A CLIENT span calls the service of its child SERVER span, or else the Component that `data_peer_components` gives for its `server.address` (or `net.peer.name`). An edge is `declared`, `observed` or `both`; an `observed` one is a hidden coupling. A call with an end that is not a Component is listed in `unmapped_peers`, including a service call that never reached its callee. `observed.json` ([schema](schemas/observed.schema.json)) holds Component ids; its edges to a Component the plan no longer has are dropped.

To try it on the fixtures, with no estate (do not commit the `state/` files this writes):

```sh
uv run recoverable discover --plan tests/fixtures/discovery/plan.json \
  --traces tests/fixtures/discovery/traces --as-of 2026-12-08T00:00:00Z
```

### Live Discovery

On a deployed estate, `make discover` runs one Discovery against it. Probe it first, so the traces hold every call:

```sh
cd PATH_TO_CHECKOUT_THAT_DEPLOYED   # Declared Dependencies come from this code
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity
export RECOVERABLE_STATE_BUCKET=YOUR_BOOTSTRAP_BUCKET
make demo-up                        # once per session
API=$(terraform -chdir=infra/estate output -raw api_url)
uv run recoverable probe --catalog "$API" --duration 60
make discover                       # a few seconds after the Probes, within 15 minutes
```

The target reads the deployed state and a plan into a temporary directory that is removed on exit (both hold the database password), and the last 15 minutes of traces from the estate's bucket. It runs `recoverable discover --state` and `recoverable ledger-guard --base origin/main`, so the branch must contain `origin/main`. It writes:

- `state/graph.json` with `basis: state` (Components and peer addresses from state, Declared Dependencies from the plan) and `state/observed.json`;
- `unmanaged_resources` in `graph.json`: every resource of the `us-east-1` Resource Explorer index whose ARN is not in state and that no line of `unmanaged-exclusions.yaml` excludes. Each is `{id, type}`, `id` being the ARN after the account id. The run needs `resource-explorer-2:Search`; with no credentials it writes nothing and exits 1;
- one new Discovery Record under `evidence/ledger`, stamped with the Controls in `controls/`, counting them. Only a `--state` run writes one.

`unmanaged-exclusions.yaml` is plain data, one reason per line: the bootstrap layer, other projects' resources, the account's defaults and what AWS makes for a managed resource. Name a resource by id rather than excluding a whole type, or a hand-made resource of that type is hidden. To check it end to end, create an SQS queue named `recoverable-console-check` in the console, wait until `aws resource-explorer-2 search --region us-east-1 --query-string 'service:sqs'` shows it, run `make discover`, and delete the queue. The index can list a deleted resource for up to 36 hours, so a live run asks IAM and EC2 whether a listed IAM role, IAM policy or Elastic IP still exists and drops it if not (other types keep the index's word, and a new resource appears once indexed).

It never commits or pushes. Inspect the files, then commit them: a committed ledger file can never be changed or removed. Each run adds another record.

### Account balances and synthetic payments

`GET /balance?account=ACCOUNT` returns `{"account": "ACCOUNT", "balance_cents": N}`. The balance is incoming payments minus outgoing payments; unknown accounts have zero balance. A bare `/balance` uses `synthetic-balance` for the catalog probe. Database or ledger failures return a non-success status.

Synthetic payments must include `x-recoverable-synthetic: true` and both accounts must start with `synthetic-`. They are recorded, but excluded from ordinary account balances. Synthetic-account balances include their recorded transfers. Mixed accounts and unmarked new synthetic payments are rejected; historical retries can be replayed. Pause synthetic traffic during the first upgrade from the old version: old API and payments tasks discard the marker, so they cannot safely process marked traffic. Resume it after `make demo-up` reports all services stable. During later rolling deployments, synthetic writes may fail until compatible ledger tasks are available.

For a live check, the operator starts from the checkout containing this branch, runs `make demo-up`, then `RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_sample_payments.py -k live_balance_and_synthetic_isolation`. Keep the estate up for the rest of the working session, and run `make demo-down` once at its end. See the AWS login instructions in the agent notes before running these commands.

### Card-network switch and pending payments

The card-network stub reads `/recoverable/card-network/mode` from SSM at runtime.
Its initial value is `ok`. A value of `fail`, a missing or invalid value, an
unavailable parameter, or a stale reading makes authorization unavailable.
The stub polls at least once per second. Payments still require Redis and the
ledger: when authorization is unavailable, a successfully recorded payment
returns HTTP 202 with `status: pending_authorization`. It does not affect
balances until background workers settle it after recovery. Repeating the
same idempotency key returns the same payment and its current status (202 while
pending, 201 after settlement). Pending amounts count towards the daily limit.

For a live check, the operator should first start the estate using the login
and credential export instructions above. From the checkout under test:

```sh
cd /Users/dillonheffernan/.codex/worktrees/ca23/recoverable
make demo-up
aws ssm put-parameter --name /recoverable/card-network/mode --type String --value fail --overwrite --region us-east-1
```

After at least one second, submit a payment to the API with a unique
`Idempotency-Key` and confirm HTTP 202 and `pending_authorization`. Restore
`ok` with the same command, changing `--value fail` to `--value ok`; without
submitting another payment, poll its GET endpoint and the recipient balance
until the payment is `settled` and the balance has changed once. Keep the
estate for other live checks in the session, then run `make demo-down` once.
## Evidence Ledger guard and schemas

Files under `evidence/ledger` and `slo/sli` are append-only. Before pushing a commit that adds one, run `uv run recoverable ledger-guard --base origin/main` (after fetch and rebase) and push only if it exits 0. `schemas/record.schema.json` describes a ledger file; regenerate it with `uv run recoverable schemas` after changing a record model. Details and exit codes are in [`docs/ci.md`](docs/ci.md).

`uv run recoverable slo harvest --day YYYY-MM-DD` reads that UTC day's completed `resilience-check` runs from the Actions API (`GITHUB_TOKEN`, `GITHUB_API_URL`, `--repo` or `GITHUB_REPOSITORY`) and writes `slo/sli/<day>.jsonl` with a latency and a success point per run and one `evidence-freshness` point (good when `core.status` finds no Stale Critical Dependency in `--graph`, `--catalog` and `--ledger` as of the day's end), so a day with no runs still has one; it exits 1 and leaves the file alone if one exists. The `sli` workflow (`.github/workflows/sli.yml`) runs it daily at 00:17 UTC for the previous day, or by dispatch with a `day`, then commits the file to `main` and rebuilds Pages; it does nothing if that day's file is already on `main`, and uses no AWS role or secret ([`docs/ci.md`](docs/ci.md)).

### Catalog probes

Run both catalog-defined transactions against the estate origin with
`uv run recoverable probe --catalog http://ALB-DNS-NAME`. Each output line is
JSON with `service`, request-start `offset_s` on a shared monotonic clock,
`ok`, and `status` (null for timeout or connection failure). Use
`--catalog-path PATH` to select another catalog and `--duration 60` for a
bounded run. The existing URL probe and `--payment` modes remain available.

To check the deployed acceptance criterion, the operator can run the following
from the checkout containing this branch. The live test measures an ordinary
account balance before and after the actual 60-second catalog run and checks
both timelines; keep the estate running for other checks in the session.

```sh
cd /Users/dillonheffernan/.codex/worktrees/e361/recoverable
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity   # confirm the role ARN before deployment
make demo-up
RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_sample_payments.py -k live_catalog_probes_preserve_ordinary_balance
make demo-down
```

### Trace export verification

During the shared live session, run the following from the checkout containing this branch. The live test sends synthetic payment and balance traffic for one minute, then reads the disposable trace bucket and checks service identities, UTC partitions and datastore peer addresses, including the planted payments-to-postgres connection.

```sh
cd /Users/dillonheffernan/.codex/worktrees/5ed3/recoverable
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity
make demo-up
RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_tracing.py -k live_exported_trace_edges
# Keep the estate up for other live checks in this session.
make demo-down
```

The collector writes OTLP JSON to the private, disposable bucket named by `terraform -chdir=infra/estate output -raw trace_bucket_name`. Collector errors appear in each service's CloudWatch log group under the `otel-collector` stream prefix. Teardown removes the objects and bucket; the existing teardown check runs afterward.

## Runbooks

`uv run recoverable runbooks` writes one Markdown Runbook per Business Service in the catalog, `<id>.md`, from the graph and the templates in `templates/runbook/`. Defaults: `--graph state/graph.json`, `--catalog services.yaml`, `--ledger evidence/ledger`, `--out runbooks`, and `--as-of` the run's start time (UTC RFC 3339 with `Z`). The same graph, catalog, templates and `--as-of` give byte-identical files.

With `--base-graph PATH`, `--graph` is the proposed graph: the command prints a unified diff for each Business Service whose Runbook changes, writes no files, and prints nothing when none does. Both sides use the same catalog, templates, ledger and `--as-of`; the same function, `core.runbook.diff`, is what the Resilience Check calls.

Each Runbook shows its Coverage and, for every Critical Dependency, its Dependency Status with the date, Disruption Duration and record id of the latest Result in the Evidence Ledger. The status comes from the latest Result recorded at or before `--as-of`: Passing or Failing, or Stale if that record is more than 90 days old (even a failed one); an aborted Result is Failing, and no Result is Untested. A missing `--ledger` means every Critical Dependency is Untested. The command prints the overall Coverage when it finishes.

Each Critical Dependency also carries that Component's recovery steps, from `templates/runbook/recovery/<component>.md.j2` (api, payments-svc, ledger-svc, postgres, redis, card-network), or `generic.md.j2` for any other Component. The steps describe only behavior the estate and sample app have; a missing `recovery/generic.md.j2` exits 1.

It writes nothing unless every input is valid, including every ledger file: a missing or invalid graph, catalog or template, a catalog Business Service the graph has no Dependencies for (the graph predates the catalog), or an `--out` that cannot be created exits 1 with one line naming the file. Generated Runbooks are committed only from a real run, never from a fixture or test (AD-13).

## Report

`uv run recoverable report` writes `site/data/site-data.json` (the validated export, [schema](schemas/site-data.schema.json)) and renders `site/index.html` from that file alone (the published site has the report at `/report/`, see below), with the template `templates/report/report.html.j2`. The page shows overall and per-Business-Service Coverage, each Critical Dependency's Dependency Status, each Business Service's Impact Tolerance against the measured Disruption Duration of its latest Result (`at least N s` where the Experiment aborted), the Concentration Risks, and the Third-Party Components in a section of their own; the export also carries `slos[]`, each Pipeline SLO's attainment and remaining error budget from `core.slo` over the committed `slo/sli` points (seeded ones flagged); it computes nothing and loads nothing from another origin. Defaults: `--graph state/graph.json`, `--catalog services.yaml`, `--ledger evidence/ledger` (missing means all Untested), `--slos slo/slos.yaml`, `--sli slo/sli` (missing means no points), `--templates templates/report`, `--out site`, `--as-of` now. The same inputs and `--as-of` give byte-identical files. Any bad input exits 1 with `path: reason` and writes nothing. `site/` is untracked (gitignored). A push to `main` publishes it to GitHub Pages with `--as-of` set to the HEAD commit time; `./scripts/build-pages.sh` builds the same site locally (the report goes to `site/report/`, `--out DIR` changes the site directory and other options go to `recoverable report`).

`make dashboard` runs `./scripts/build-pages.sh`, which builds the whole published site into `site/`: the Tier 2 dashboard (`dashboard/`, Vite and TypeScript, Node 24 or later) at the root, and the report above at `site/report/`, both from the one `site-data.json` that `recoverable report` writes (the dashboard reads `site/data/site-data.json`, a copy of it). `make dashboard-preview` serves `site/` at http://localhost:4173, and `make dashboard-smoke` builds it and runs the Playwright smoke test (P2-016), which loads the dashboard and the report and asserts that every request is a static GET from the page's own origin (once: `cd dashboard && npx playwright install chromium`). `make demo` builds the same site. A push to `main` publishes it to GitHub Pages, and `experiment.yml` calls `pages.yml` after its own push, since a push made with `GITHUB_TOKEN` starts no workflow. After a schema change, run `npm run types` in `dashboard/` to regenerate its types.

## Resilience Check

`uv run recoverable check --base-graph PATH --head-graph PATH [--ledger DIR] [--catalog PATH] [--slos PATH] [--sli DIR] [--as-of TIME]` prints the Resilience Check comment for a change to stdout and writes no file. It starts with the marker `<!-- recoverable:resilience-check -->` and lists titled sections, each left out when empty: Runbook Diffs (one `diff` block per changed Business Service), Untested Dependencies (per Business Service, from the head graph), Concentration Risks that are in the head graph and not in the base, Policy Findings, and Error budget. The Error budget section lists each Pipeline SLO whose remaining error budget is 0 at `--as-of`, from `core.slo` over the `--sli` points, with its attainment and target (labelled seeded when its window includes seeded points), and links the [error budget policy](docs/error-budget-policy.md); it is advisory and never changes the exit code. With nothing to report it prints the marker and one no-change line; when Error budget is the only section, the no-change line stays before it. Defaults match `runbooks` and `report`: `--catalog services.yaml`, `--ledger evidence/ledger` (missing means all Untested), `--slos slo/slos.yaml`, `--sli slo/sli` (missing means no points), `--as-of` now. A missing or invalid graph, catalog, ledger or SLO file, or a catalog Business Service absent from a graph, names the path on stderr and exits 1 with nothing on stdout.

Instead of the graphs, `--base-plan PATH --head-plan PATH --observed PATH` take `terraform show -json` of an empty-state, no-refresh plan of the base and the head commit, and `observed.json` from the base commit; the check builds both graphs itself, both stamped with `--as-of`, with the same Discovery readers. The catalog is read leniently: a Business Service without a Probe or an Impact Tolerance still gets its comment (its Runbook says the tolerance is not set); every other catalog error exits 1. `--observed` is only for plans, and the plans and graphs cannot be mixed.

The import contract that lets only `cli.discover` read Terraform plans and traces now also lets `cli.check` read the plans (never traces), because the check builds its graphs from the pull request's plans. `recoverable.core.check` stays pure. `tests/support/plans.py` `with_config_svc` makes the hand-made head plan used in tests; only the real pull request proves it against Terraform's own output.

`--post-to OWNER/REPO#N` also creates or updates the one pull request comment that starts with the marker (a later run patches it; a second comment is never made). It prints the comment first, then posts it with `GITHUB_TOKEN` against `GITHUB_API_URL` (default `https://api.github.com`), using only the standard library. A missing token, or a post the API refuses or cannot be reached for, names the repository and pull request on stderr and exits 1. An advisory Policy Finding never changes the exit code; a finding whose severity is `gating` is marked `**GATING**` in the comment, which says the check failed because of it, and the command exits 1 after printing and posting the comment. Every shipped Policy is advisory. `.github/workflows/resilience-check.yml` runs this on every non-fork pull request as the read-only `recoverable-check` role: it plans the base and the head side by side on a local backend (an override file replaces the `s3` backend, because `plan` fails after `init -backend=false`), an empty state and `-refresh=false`, passes the head commit time as `--as-of` and the base commit's `evidence/ledger`, `state/observed.json`, `policies/`, `slo/slos.yaml` and `slo/sli` (so a pull request cannot change the Policies or the SLO targets that judge it; `test.yml` still runs `conftest verify` on the pull request's own `policies/`), and needs the repository variable `AWS_CHECK_ROLE_ARN` ([checklist](docs/ci-secrets-checklist.md#aws-identity)). Only a real pull request proves the workflow end to end.

### Run an Experiment

Operator only, on the deployed estate with exported AWS credentials: `make experiment COMPONENT=card-network [VARIANT=redis-forced-abort]` (the guarded wrapper around `uv run recoverable experiment COMPONENT [--variant NAME]`). The entry is `--variant` if given, else COMPONENT, and its `target_component` must be COMPONENT. The command reads the API address (the load balancer `recoverable-demo`) and every tag from AWS, refuses unless the Component and each resource of the entry carry `recoverable:demo=true`, runs the Experiment, writes one record to `evidence/ledger`, and regenerates the Runbooks of the Business Services in the Blast Radius. A Failed Result still exits 0; refusal, a missed baseline and AWS errors exit 1, and an interrupt or SIGTERM rolls the fault back and exits 130 with no record. If only the Runbook step fails (or is interrupted) the record is kept: run `recoverable runbooks`. Nothing is committed or pushed. The `experiment` workflow (Actions → Run workflow, `experiments` environment) does the same with the `recoverable-experiment` role and then commits and pushes the record and Runbooks to `main` (see `docs/ci.md`).

### First live Experiments

Operator only, from this checkout, with exported credentials (see `AGENTS.md`). One estate for the session: `make demo-up` once, the runs below, then one `make demo-down`.

1. `make experiment COMPONENT=card-network`: Make a payment passes through `pending_authorization`.
2. Refusal: remove the demo tag from the `api` FIS template (`aws fis untag-resource --resource-arn <arn> --tag-keys recoverable:demo`), then `make experiment COMPONENT=api`. It exits 1, logs `experiment refused run_id=...` and writes no ledger file. `make demo-up` restores the tag.
3. `make experiment COMPONENT=redis VARIANT=redis-forced-abort`: the record says aborted and redis recovers.
4. `make experiment COMPONENT=redis`: Make a payment fails with a measured recovery, not an abort.
5. `RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_first_live_experiments.py`, then commit the new `evidence/ledger` files and Runbooks once `uv run recoverable ledger-guard --base origin/main` passes.

### Calibrate the Impact Tolerances

Operator only, from this checkout, with exported credentials (see `AGENTS.md`), in the same estate session as the first live Experiments (`make demo-up` once, one `make demo-down` at the end). Each Experiment writes a record and refreshes its Runbooks, so run them in this order:

1. `make experiment COMPONENT=api`, then `payments-svc`, `ledger-svc`, `postgres` and `card-network` (skip any with a fresh record from the first live Experiments). These are meant to pass.
2. `uv run python scripts/calibrate_tolerances.py`: it takes the latest non-aborted record of each of those five, finds the slowest recovery, and prints the Impact Tolerance at 1.5 x that (rounded up to 10 s, and never below 50 s: FIS cannot blackhole for less than one minute, so a shorter tolerance leaves no room for the redis run to recover before its abort deadline) and whether the redis fault still satisfies `tolerance < redis fault < 2 x tolerance`.
3. Check in the RDS events (`aws rds describe-events --source-type db-instance --source-identifier recoverable-postgres --duration 120`) that postgres really failed over (a failover event, not only a reboot).
4. Set `impact_tolerance.seconds` in `services.yaml` for both Business Services. If the redis fault is outside the window, shorten it in `infra/estate/fis_experiments.tf` (`PT…`) and in `experiments.yaml` (`fault_duration_s`), then `make demo-up` to apply the template.
5. Re-run every Experiment you ran in step 1 so each Result carries the new tolerance, then `make experiment COMPONENT=redis` last: its record is the one Failed Result, `make-a-payment` with redis, Coverage 8/9. The forced-abort record from the first live Experiments stays in the ledger.
6. `RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_calibrated_tolerances.py`, then commit the new `evidence/ledger` files, both Runbooks, `services.yaml` and any template change once `uv run recoverable ledger-guard --base origin/main` passes.

### Capture the scrubbed fixture corpus

From the checkout under test, during the shared live estate session:

```sh
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity
make demo-up
RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_tracing.py -k live_exported_trace_edges
make fixtures
uv run pytest tests/test_fixture_capture.py tests/test_fixture_scrubber.py tests/test_repo_guards.py
# Inspect tests/fixtures/estate/{plan,untagged-plan,state,trace}.json before committing.
# At the end of the shared session:
make demo-down
```

`make fixtures` reads the deployed state and a trace object, and creates both
plans against isolated empty local state. It stages and scans the scrubbed files
before replacing the corpus. See `tests/README.md` for output details.

## Ask the ledger

Four saved queries, in `sql/queries/`, ask the Evidence Ledger questions in SQL. `recoverable sql` runs one with an in-memory DuckDB straight over the record files: there is no database to start or load, it needs no AWS credentials and it writes nothing. The SQL is an oracle that checks the Python that owns each answer, and it never feeds a published output: the report, the dashboard export, the Runbooks and the Resilience Check do not read it, which `lint-imports` enforces.

Run these from the repository root: the queries and the default files are found relative to the current directory. `--as-of` sets the time a question is asked at (now, if omitted), and records after it are ignored, so each command below keeps printing the same output as records are appended.

Three more options point a query at other files than the committed ones. `--ledger` changes the records that every query reads. `--controls` names the Control Map, which every query loads, so an unusable one stops any of them; only `controls-not-evidenced` uses its Controls in the answer. `--graph` names the graph file, which only `coverage` reads.

What was the latest Experiment on each target Component?

```sh
uv run recoverable sql latest-experiment-per-component --as-of 2026-12-12T00:00:00Z
```

```text
target_component  record_id                   recorded_at                  fault_type          aborted
api               01M9K87YTE4EATRBJD1F9WP9P7  2026-12-11T19:12:43.759571Z  task-stop           false
card-network      01M9K84W2JM70SX2HJ03WQSH39  2026-12-11T19:10:53.766382Z  third-party-outage  false
ledger-svc        01M9K8EENKZ7WD01SSKR4HRXRX  2026-12-11T19:16:40.969164Z  task-stop           false
payments-svc      01M9K8BAAVXV2N46ZXGXVF3PCY  2026-12-11T19:14:26.453148Z  task-stop           false
postgres          01M9K8JJ0GDMP0YZA44S2XRQTG  2026-12-11T19:19:06.404441Z  failover            false
redis             01M9K8PZZNJ4VHST8E67NQYBN5  2026-12-11T19:21:18.104861Z  network-blackhole   false
```

How did each Business Service's latest Results compare with its Impact Tolerance? An aborted Result's Disruption Duration is a lower bound (`at-least`).

```sh
uv run recoverable sql results-against-tolerance --as-of 2026-12-12T00:00:00Z
```

```text
business_service  component     record_id                   recorded_at                  disruption_duration_s  disruption_bound  impact_tolerance_s  passed  aborted
make-a-payment    api           01M9K87YTE4EATRBJD1F9WP9P7  2026-12-11T19:12:43.759571Z  0.0                    measured          50.0                true    false
make-a-payment    card-network  01M9K84W2JM70SX2HJ03WQSH39  2026-12-11T19:10:53.766382Z  0.0                    measured          50.0                true    false
make-a-payment    ledger-svc    01M9K8EENKZ7WD01SSKR4HRXRX  2026-12-11T19:16:40.969164Z  0.0                    measured          50.0                true    false
make-a-payment    payments-svc  01M9K8BAAVXV2N46ZXGXVF3PCY  2026-12-11T19:14:26.453148Z  0.0                    measured          50.0                true    false
make-a-payment    postgres      01M9K8JJ0GDMP0YZA44S2XRQTG  2026-12-11T19:19:06.404441Z  23.00091               measured          50.0                true    false
make-a-payment    redis         01M9K8PZZNJ4VHST8E67NQYBN5  2026-12-11T19:21:18.104861Z  60.73081499999999      measured          50.0                false   false
view-balance      api           01M9K87YTE4EATRBJD1F9WP9P7  2026-12-11T19:12:43.759571Z  0.0                    measured          50.0                true    false
view-balance      ledger-svc    01M9K8EENKZ7WD01SSKR4HRXRX  2026-12-11T19:16:40.969164Z  0.0                    measured          50.0                true    false
view-balance      postgres      01M9K8JJ0GDMP0YZA44S2XRQTG  2026-12-11T19:19:06.404441Z  18.021927              measured          50.0                true    false
```

What is Coverage, per Business Service and overall?

```sh
uv run recoverable sql coverage --as-of 2026-12-12T00:00:00Z
```

```text
business_service  passing  total
make-a-payment    5        6
view-balance      3        3
(overall)         8        9
```

Which Controls were not Evidenced? This one asks partway through 2026-12-09, when the ledger held one Discovery Record and no Experiment Record. A Control whose latest record is more than 90 days before `--as-of` is listed as `Lapsed`.

```sh
uv run recoverable sql controls-not-evidenced --as-of 2026-12-09T12:00:00Z
```

```text
control               status       latest_recorded_at
dora:Art.24           No Evidence
dora:Art.25           No Evidence
dora:Art.28           No Evidence
nist-csf-2.0:RC.RP    No Evidence
pra-fca:PRA-OR-5.1    No Evidence
pra-fca:SYSC-15A.5.3  No Evidence
```

`uv run pytest tests/sql` compares each query with its Python owner (`parse_record`, `core.status` and `core.evidence`) on the fixture ledgers and the committed one, checks that running them leaves the ledger unchanged, and checks that the commands above print exactly the output shown.

## Graph database

The Blast Radius, Critical Dependency and Concentration Risk computations also run as named Cypher queries in a local Neo4j Community database. They check `core.graph` and feed no Runbook, report or check. Neo4j runs in Docker on 127.0.0.1 with authentication off, needs no AWS credentials and costs nothing. `recoverable graphdb load` clears the database and loads `state/graph.json` and `services.yaml` (`--graph` and `--catalog` change them): Components as nodes, `edges[]` as `CALLS` relationships with `hidden_coupling`, and each Business Service with its entry point and its does-not-call and non-critical Components. It never loads `dependencies[]`, so the queries recompute them.

```sh
make graphdb-up
uv run recoverable graphdb load
```

The queries are in `graphdb/queries/`. On the committed graph they print:

```sh
uv run recoverable graphdb query blast-radius --component postgres
```

```json
{
  "component": "postgres",
  "business_services": [
    "make-a-payment",
    "view-balance"
  ]
}
```

```sh
uv run recoverable graphdb query critical-dependencies --business-service view-balance
```

```json
{
  "business_service": "view-balance",
  "dependencies": [
    {
      "component": "api",
      "critical": true,
      "noncritical_reason": null
    },
    {
      "component": "ledger-svc",
      "critical": true,
      "noncritical_reason": null
    },
    {
      "component": "postgres",
      "critical": true,
      "noncritical_reason": null
    }
  ]
}
```

```sh
uv run recoverable graphdb query concentration-risks
```

```json
{
  "concentration_risks": [
    "api",
    "ledger-svc",
    "postgres"
  ]
}
```

`make test-graphdb` runs the tests that compare each query with `core.graph` on the Discovery fixture (`tests/fixtures/discovery/graph.json`) and on hand-built graphs (a does-not-call Component, a non-critical Dependency, a cycle, `config-svc` behind `api`), and checks that the commands above print exactly the output shown. It fails, rather than skips, when the database is down or no test is selected; a plain `uv run pytest` leaves these tests out. `make graphdb-down` removes the container and its data.

**Amazon Neptune.** Neptune is not built. Neptune runs openCypher, so the model carries over as it is: `Component` and `BusinessService` nodes, `CALLS` relationships with their `hidden_coupling` and `kind` properties, and the `ENTERS`, `DOES_NOT_CALL` and `NONCRITICAL` relationships. So does most of each query: `MATCH`, unbounded variable-length `CALLS` paths, `DISTINCT`, `OPTIONAL MATCH` and `count()`. The same Python driver connects over Bolt. Four things differ. Neptune is a cluster billed by the hour, where Neo4j here is a free container. Each Bolt connection needs a SigV4-signed IAM token, which expires after about five minutes, where Neo4j here has authentication off. Neptune's openCypher compliance list does not include the `EXISTS { MATCH ... }` subqueries the queries use, or the `DETACH DELETE` that `load` uses to clear the database, so both would need testing and perhaps rewriting. A large graph would load through Neptune's openCypher CSV bulk loader from S3 rather than through `UNWIND ... CREATE` statements.
