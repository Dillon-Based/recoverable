# Operator guide

How to run Recoverable's estate on AWS, what the sample estate does, and the reference for every `recoverable` command. The [README](../README.md) says what Recoverable is and what it found; [AGENTS.md](../AGENTS.md) holds the gotchas past live runs have hit.

The estate creates billable AWS resources. Bring it up once per working session with `make demo-up`, run every live check against it, and finish with one `make demo-down`.

- [Set up](#set-up): prerequisites, AWS credentials, the bootstrap layer
- [Run the estate](#run-the-estate): bring it up, the whole loop in one command, tear it down
- [The sample estate](#the-sample-estate): the payment path and how each service behaves
- [Commands](#commands): validate, discover, runbooks, report, check, experiment, probe, ledger-guard, slo
- [Live procedures](#live-procedures): the operator-run sequences and live checks
- [Local checks](#local-checks)

The `sql` and `graphdb` commands are documented in the README, under "Ask the ledger" and "Graph database".

## Set up

### Prerequisites

Install Terraform >= 1.5, AWS CLI, Docker with a running daemon, and Python 3.12 with `uv`. Configure AWS credentials with permission to manage the resources in the Terraform configurations. All resources are pinned to `us-east-1`. The estate creates billable AWS resources; remove it when finished. The Resilience Check, its tests and `make demo` (which checks for it before deploying) also need Conftest 0.71.1 on PATH (`brew install conftest`, or the pinned release from the Conftest GitHub releases); `make policy-test` runs the Policies' own tests.

#### AWS credentials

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

### Bootstrap (manual, persistent)

Bootstrap holds what outlives the estate: the state bucket, three GitHub Actions roles, a budget alert and the `us-east-1` Resource Explorer index. All are tagged `recoverable:layer = bootstrap`, so `make demo-down` and the teardown check leave them alone.

Choose a globally unique S3 bucket name (reuse it if the bucket already exists). Bootstrap has local Terraform state that lives only in the main checkout: keep `infra/bootstrap/terraform.tfstate` and its backups secure and backed up outside version control. Do not delete or lose this state.

Create the `experiments` GitHub environment **before** applying (see [the checklist](ci-secrets-checklist.md#aws-identity)): `recoverable-experiment` trusts any run in that environment, so its `main`-only deployment rule is what keeps other branches out.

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

Always pass `-state`: a worktree has no state of its own, so without it Terraform tries to create everything again. Read the plan first. Adding only the forecast role and inline policy should add two resources and destroy none. Until the branch is merged, do not apply bootstrap from `main`, which would destroy what the branch added.

The budget covers the whole account: 50 USD a month by default (`-var=budget_limit_usd=N` to change it), with email at 80% forecast and 100% actual spend.

#### Check the applied layer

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

## Run the estate

### Run and remove the estate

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

Operator only, signed in as in "AWS credentials", and with `RECOVERABLE_STATE_BUCKET` set (see `AGENTS.md`). The run outlasts the 15-minute `aws login` keys: Terraform refreshes through the `recoverable-terraform` profile (or, without it, gets a fresh export per call) and the Python steps refresh from the login cache. `make demo` runs, in order: the `up` steps above, 60 s of catalog Probe traffic, `make discover`, `recoverable runbooks`, `make experiment` for each target Component in `experiments.yaml` (the normal entry; never the `component:` variants such as `redis-forced-abort`), `recoverable forecast --what-if` (see [Redis fallback comparison](#redis-fallback-comparison)), and `./scripts/build-pages.sh` (the dashboard at `site/`, the report at `site/report/`, as of now). It then checks that the run left exactly one new Discovery Record, exactly one new Experiment Record per target Component, regenerated Runbooks and a built `site/index.html` and `site/report/index.html`, and prints what to commit.

It stops at the first failing step and says which (`demo: step failed: experiment api`). It leaves the estate up, so run `make demo-down` when finished. It commits and pushes nothing. After it, run `uv run recoverable ledger-guard --base origin/main`, then commit `evidence/ledger`, `runbooks`, `state` and `what-if` yourself.

For trace evidence, start `make demo` with no uncommitted code changes, then run `make demo-down` from that same checkout and commit, against the same estate. Both targets write criterion-level results to the main checkout's `_bmad-output/test-artifacts/live-verification-results.json`. Use the same `LIVE_RESULTS=path` on both commands to choose a different file. A demo's own outputs (`state/`, `runbooks/`, `what-if/` and new ledger records) do not count as changes, so they can stay uncommitted between runs. The end-to-end result stays blocked until teardown completes and the bootstrap bucket is verified.

### Live evidence

One session that gives the trace everything it can observe. It reads the commit on `main`, so merge first, and trace before committing the run's outputs: a new commit makes the records stale. Sign in as in "AWS credentials".

```sh
cd PATH_TO_CHECKOUT
git pull
make demo-up
gh workflow run aws-oidc.yml
gh workflow run forecast.yml --ref main
gh workflow run experiment.yml -f component=api   # needs the estate up
gh run list --limit 5                             # wait until all three succeed
git pull                                          # the experiment pushed its record to main
make demo
make test-live          # stops one api task and flips the card-network switch, and restores both
make demo-down
make evidence-github    # reads GitHub and AWS; changes neither
```

`make evidence-github` prints one line per criterion. `blocked` says what has not run yet; `fail` says what it saw that contradicts the criterion. A workflow run counts when it ran the same code as `HEAD`, so a squash merge or a bot's ledger commit does not discard it. It expects the pull request from `example/config-svc` to be open with its check comment.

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

## The sample estate

### The payment path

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

### Service behaviour

Each application service runs two tasks. Cloud Map records have a five-second TTL.
Taggable resources inherit `recoverable:component=_platform`; component resources
carry their own name, and the API service has `recoverable:entry-point=true`.
The `data_peer_components` Terraform output pairs Postgres and Redis peer
addresses with Component names. Inter-service clients retry transport failures,
including incomplete response reads, once with the same request identity; HTTP
responses are not retried. A repeat request while the first payment is in flight
can return 409; retry the same key later to retrieve the recorded result.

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
and credential instructions in "AWS credentials". From the checkout under test:

```sh
cd PATH_TO_CHECKOUT_UNDER_TEST
make demo-up
aws ssm put-parameter --name /recoverable/card-network/mode --type String --value fail --overwrite --region us-east-1
```

After at least one second, submit a payment to the API with a unique
`Idempotency-Key` and confirm HTTP 202 and `pending_authorization`. Restore
`ok` with the same command, changing `--value fail` to `--value ok`; without
submitting another payment, poll its GET endpoint and the recipient balance
until the payment is `settled` and the balance has changed once. Keep the
estate for other live checks in the session, then run `make demo-down` once.

### FIS sidecar

The `api`, `payments-svc` and `ledger-svc` task definitions carry the AWS FIS SSM-agent sidecar (container `amazon-ssm-agent`, script `infra/estate/fis-ssm-sidecar.sh`, from the [FIS ECS task-action docs](https://docs.aws.amazon.com/fis/latest/userguide/ecs-task-actions.html)) and set `enableFaultInjection` and `pidMode: task`. Each task registers itself as an SSM managed instance tagged with its `ECS_TASK_ARN` and deregisters when it stops. Check with:

```sh
aws ssm describe-instance-information --region us-east-1 --filters Key=tag-key,Values=ECS_TASK_ARN
```

## Commands

### Service catalog validation

Run `uv run recoverable validate` from the checkout root to validate `services.yaml`, or pass a catalog path as an argument. The command checks the catalog without AWS credentials and reports invalid fields with the service ID and file name. CI runs this check independently of the test job. The balance Probe uses the public endpoint; validation does not check that endpoints are live.

### Discovery

The catalog does not list a Business Service's Dependencies. `uv run recoverable discover --plan PLAN.json` reads it (`--catalog PATH`, default `services.yaml`) and derives them as every Component reachable from the entry point in the plan, all critical ([ADR 0001](adr/0001-dependencies-critical-by-default.md)). Two optional maps per Business Service adjust that:

- `does_not_call`: Component id to a reason. Reachability never enters that Component, so what is reachable only through it is left out too. It cannot name the entry point or a Component also in `dependencies`.
- `dependencies`: marks a reachable Component non-critical with `{critical: false, noncritical_reason: ...}`. It never adds or removes a Dependency.

`discover` writes `state/graph.json` and prints the Dependency count, the Concentration Risks, the hidden couplings and the unmapped peers. It writes nothing and exits 1 if an input is unusable, the catalog is invalid or an entry point is not in the plan.

#### Observed Dependencies

Without a trace flag the graph holds only Declared Dependencies. Add one of:

- `--traces DIR` or `--traces s3://BUCKET/PREFIX`: read OTLP JSON trace exports (`*.json` under a directory; from a bucket, every object under the prefix modified since the window started, which needs AWS credentials). Also writes `state/observed.json`.
- `--observed state/observed.json`: reuse saved observations, with no traces or estate. The file is not rewritten.

Only calls whose CLIENT span starts in the 15 minutes before `--as-of` count (`--trace-window MINUTES`); the child SERVER span may start outside that window. If there are no such calls, or a Business Service's entry point made none of them, nothing is written, so an earlier `observed.json` survives. A deployed estate is never silent (`payments-svc` polls `card-network`), but `api` only calls others when it serves a request. `--traces` also needs a plan whose `data_peer_components` output is known, so a plan made from an empty state will not do.

A span's caller is its `service.name`. A CLIENT span calls the service of its child SERVER span, or else the Component that `data_peer_components` gives for its `server.address` (or `net.peer.name`). An edge is `declared`, `observed` or `both`; an `observed` one is a hidden coupling. A call with an end that is not a Component is listed in `unmapped_peers`, including a service call that never reached its callee. `observed.json` ([schema](../schemas/observed.schema.json)) holds Component ids; its edges to a Component the plan no longer has are dropped.

To try it on the fixtures, with no estate (do not commit the `state/` files this writes):

```sh
uv run recoverable discover --plan tests/fixtures/discovery/plan.json \
  --traces tests/fixtures/discovery/traces --as-of 2026-12-08T00:00:00Z
```

#### Live Discovery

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

### Runbooks

`uv run recoverable runbooks` writes one Markdown Runbook per Business Service in the catalog, `<id>.md`, from the graph and the templates in `templates/runbook/`. Defaults: `--graph state/graph.json`, `--catalog services.yaml`, `--ledger evidence/ledger`, `--out runbooks`, and `--as-of` the run's start time (UTC RFC 3339 with `Z`). The same graph, catalog, templates and `--as-of` give byte-identical files.

With `--base-graph PATH`, `--graph` is the proposed graph: the command prints a unified diff for each Business Service whose Runbook changes, writes no files, and prints nothing when none does. Both sides use the same catalog, templates, ledger and `--as-of`; the same function, `core.runbook.diff`, is what the Resilience Check calls.

Each Runbook shows its Coverage and, for every Critical Dependency, its Dependency Status with the date, Disruption Duration and record id of the latest Result in the Evidence Ledger. The status comes from the latest Result recorded at or before `--as-of`: Passing or Failing, or Stale if that record is more than 90 days old (even a failed one); an aborted Result is Failing, and no Result is Untested. A missing `--ledger` means every Critical Dependency is Untested. The command prints the overall Coverage when it finishes.

Each Critical Dependency also carries that Component's recovery steps, from `templates/runbook/recovery/<component>.md.j2` (api, payments-svc, ledger-svc, postgres, redis, card-network), or `generic.md.j2` for any other Component. The steps describe only behavior the estate and sample app have; a missing `recovery/generic.md.j2` exits 1.

It writes nothing unless every input is valid, including every ledger file: a missing or invalid graph, catalog or template, a catalog Business Service the graph has no Dependencies for (the graph predates the catalog), or an `--out` that cannot be created exits 1 with one line naming the file. Generated Runbooks are committed only from a real run, never from a fixture or test (AD-13).

### Report

`uv run recoverable report` writes `site/data/site-data.json` (the validated export, [schema](../schemas/site-data.schema.json)) and renders `site/index.html` from that file alone (the published site has the report at `/report/`, see below), with the template `templates/report/report.html.j2`. The page shows overall and per-Business-Service Coverage, each Critical Dependency's Dependency Status, each Business Service's Impact Tolerance against the measured Disruption Duration of its latest Result (`at least N s` where the Experiment aborted), the Concentration Risks, and the Third-Party Components in a section of their own; the export also carries `slos[]`, each Pipeline SLO's attainment and remaining error budget from `core.slo` over the committed `slo/sli` points (seeded ones flagged); it computes nothing and loads nothing from another origin. Defaults: `--graph state/graph.json`, `--catalog services.yaml`, `--ledger evidence/ledger` (missing means all Untested), `--slos slo/slos.yaml`, `--sli slo/sli` (missing means no points), `--templates templates/report`, `--out site`, `--as-of` now. The same inputs and `--as-of` give byte-identical files. Any bad input exits 1 with `path: reason` and writes nothing. `site/` is untracked (gitignored). A push to `main` publishes it to GitHub Pages with `--as-of` set to the HEAD commit time; `./scripts/build-pages.sh` builds the same site locally (the report goes to `site/report/`, `--out DIR` changes the site directory and other options go to `recoverable report`).

`make dashboard` runs `./scripts/build-pages.sh`, which builds the whole published site into `site/`: the Tier 2 dashboard (`dashboard/`, Vite and TypeScript, Node 24 or later) at the root, and the report above at `site/report/`, both from the one `site-data.json` that `recoverable report` writes (the dashboard reads `site/data/site-data.json`, a copy of it). `make dashboard-preview` serves `site/` at http://localhost:4173, and `make dashboard-smoke` builds it and runs the Playwright smoke test (P2-016), which loads the dashboard and the report and asserts that every request is a static GET from the page's own origin (once: `cd dashboard && npx playwright install chromium`). `make demo` builds the same site. A push to `main` publishes it to GitHub Pages, and `experiment.yml` calls `pages.yml` after its own push, since a push made with `GITHUB_TOKEN` starts no workflow. After a schema change, run `npm run types` in `dashboard/` to regenerate its types.

### Resilience Check

`uv run recoverable check --base-graph PATH --head-graph PATH --as-of TIME [--base DIR] [--catalog PATH]` prints the Resilience Check comment for a change to stdout and writes no file. It starts with the marker `<!-- recoverable:resilience-check -->` and lists titled sections, each left out when empty: Runbook Diffs (one `diff` block per changed Business Service), Untested Dependencies (per Business Service, from the head graph), Concentration Risks that are in the head graph and not in the base, Policy Findings, Error budget, and Change Cost Forecast. The Error budget section lists each Pipeline SLO whose remaining error budget is 0 at `--as-of`, from `core.slo` over the base's `slo/sli` points, with its attainment and target (labelled seeded when its window includes seeded points), and links the [error budget policy](error-budget-policy.md); it is advisory and never changes the exit code. With nothing to report it prints the marker and one no-change line; when Error budget is the only section, the no-change line stays before it. The Change Cost Forecast section is always last and advisory (it never changes the exit code): it shows the Change Risk Tier and its signals from the `change-risk-tier` Policy (each listed by id and message: `stateful-replace`, `stateful-delete`, `irreversible-change`, `untested-or-failing-dependency`, `concentration-risk-new-or-widened`, `third-party-added`, `all-business-services-reached` and `large-change`; the rule that combines them into Low, Medium or High is `combine` and `large_change_resources` in `policies/change-risk-tier.yaml`, except that a replace or delete of a stateful resource is always High), and appears only when the base's `policies/` directory holds `change-risk-tier.yaml` (the tier data) and a planned change touches a resource tagged with a Component, so a check from graphs never has it. When no other section speaks about Business Service resilience it follows the no-change line and opens by saying the tier scores the planned change itself, not graph changes. With the base's `cost-model.yaml` the section also gives a table of contained, likely and bad Failure Scenario durations for each Business Service and changed Component in its Blast Radius, each printed with its label (`measured`, `assumed`, `unmeasured` or `lower bound (aborted)`) and source (an Experiment Record's `record_id` or the `cost-model.yaml` keys), then the cost model's statement that its ranges are invented; when the changed Components reach no Business Service it says nothing is priced. A second table then gives, for each row, the Impact Tolerance from the base `services.yaml` (`none` when it gives none) and the minutes each Failure Scenario runs beyond it, max(0, duration − Impact Tolerance) at the low and high ends, with the duration's label (`<0.1 min` for a breach too small to round; `no base Impact Tolerance` for a Business Service the pull request adds, or one the base gives none). The head's tolerances are never used. One line then names the harms no figure covers: churn, regulatory exposure, partner impact, opportunity and human cost. A missing cost model gives the tier alone, without the tables or the flags. With a `pricing` block in the cost model, a Cost at Risk table follows the minutes beyond tolerance, before the unpriced line: one row each for the contained, likely and bad Failure Scenarios (with its weight), the expected cost (P(failure | tier) x the sum of P(scenario | tier) x scenario cost) and the worst case (the bad scenario, not weighted), each a low–high range labelled `unmeasured` when a duration behind it is unmeasured and `assumed` otherwise, with the minutes beyond Impact Tolerance of each Business Service on the same row (the expected row spans the scenarios with a non-zero weight). Priced: lost payments, support load and SLA credits per Business Service; internal productivity, incident labor and infrastructure once; data repair once per Component that declares it. A Business Service's duration is the longest across its Components, and Components are never summed. A change with the `irreversible-change` signal moves the whole likely weight to bad. The inputs live under `pricing` in `cost-model.yaml`: `currency`, `failure_probability` and `scenario_weights` by tier (placeholders until calibrated), `business_services` (payments per minute, fee, recapture rate, affected customers, `sla_credits` steps), `components` (a `recapture_rate` override, `data_repair_hours`), `support`, `productivity`, `incident_labor` and `infra`; all are invented for a synthetic estate. A Business Service with no `pricing.business_services` entry gets no lost payments, support load or credits, and one with no base Impact Tolerance gets no credits; the section names both. A cost model without `pricing` gives the section without the Cost at Risk table. A `pricing` block that is present but empty or incomplete, has an unknown key, a `low` above its `high`, a rate or probability above 1, scenario weights that do not sum to 1, or SLA credit steps that do not rise (`beyond_min` strictly, `low` and `high` never falling) exits 1 naming the file, with nothing on stdout. Tier data with Policies that give other than one tier result exits 1 naming the policies directory (so does tier data without `large_change_resources`, `combine.thresholds` or points for every signal id, which gives no tier result rather than a Low), and malformed tier data or a malformed cost model exits 1 naming the file, both with nothing on stdout. The tier data's `controls` maps each tier to the controls it expects, as the pull request labels that show them (shipped: Low none, Medium `rollback-tested`, High `rollback-tested`, `canary` and `deploy-window`; only those three labels and the three tiers are accepted, anything else exits 1 naming the file). The three tier-control Policies (`tier-control-rollback-tested`, `tier-control-canary`, `tier-control-deploy-window`) each give one advisory Policy Finding, naming the tier, the control and the label to add, when the tier result exists, a Component changed and the expected label is missing. They end the Change Cost Forecast section under the line `Expected controls (advisory):`, one line each in the Policy Findings format, and never appear in Policy Findings, so the comment above the section is the same as without them; with no forecast section they fall back to Policy Findings. Label names are matched exactly and are lowercase: `Canary` is not `canary`. Labels never move the tier or the forecast: the `change-risk-tier` Policy and `core.forecast` never read them. Tier data without `controls` (a base from before it) gives no tier-control finding. Without `--post-to` there is no pull request, so there are no labels and every control the tier expects is reported missing. `--as-of` is required. `--catalog` (default `services.yaml`) is the head's Catalog, which the sections about the change read. Everything that judges the change is read from the base commit's checkout, `--base DIR` (default `.`): `evidence/ledger` (missing means all Untested), `policies/`, `slo/slos.yaml`, `slo/sli` (missing means no points), `cost-model.yaml`, `state/observed.json` (needed only with the plans) and `services.yaml` (the base Catalog, read leniently). There is no flag for any one of them, so none can point at another commit; templates are read from the working directory. A missing or invalid graph, catalog, ledger, base `services.yaml` or SLO file, or a catalog Business Service absent from a graph, names the path on stderr and exits 1 with nothing on stdout.

Instead of the graphs, `--base-plan PATH --head-plan PATH` take `terraform show -json` of an empty-state, no-refresh plan of the base and the head commit; the check builds both graphs itself from them and the base's `state/observed.json`, both stamped with `--as-of`, with the same Discovery readers. The catalog is read leniently: a Business Service without a Probe or an Impact Tolerance still gets its comment (its Runbook says the tolerance is not set); every other catalog error exits 1. The plans and graphs cannot be mixed.

The import contract that lets only `cli.discover` read Terraform plans and traces now also lets `cli.check` read the plans (never traces), because the check builds its graphs from the pull request's plans. `recoverable.core.check` stays pure. `tests/support/plans.py` `with_config_svc` makes the hand-made head plan used in tests; only the real pull request proves it against Terraform's own output.

`--post-to OWNER/REPO#N` also creates or updates the one pull request comment that starts with the marker (a later run patches it; a second comment is never made). It prints the comment first, then posts it with `GITHUB_TOKEN` against `GITHUB_API_URL` (default `https://api.github.com`), using only the standard library. Before printing anything it reads the pull request's label names from `GET /repos/{repo}/issues/{n}/labels` (every page) for the tier-control Policies, never from the event payload. A missing token, a labels read the API refuses, answers unreadably or cannot be reached for (exit 1 with nothing on stdout, so an unreachable API fails here, before anything is printed), or a post the API refuses or cannot be reached for after the labels were read (exit 1 after the comment is printed), names the repository and pull request on stderr and exits 1. An advisory Policy Finding never changes the exit code; a finding whose severity is `gating` is marked `**GATING**` in the comment, which says the check failed because of it, and the command exits 1 after printing and posting the comment. Every shipped Policy that gives Policy Findings is advisory, the tier-control Policies included; `change-risk-tier` gives a tier, not a finding, so it never gates. `.github/workflows/resilience-check.yml` runs this on every non-fork pull request (`opened`, `synchronize`, `reopened`, `labeled` and `unlabeled`, so adding or removing a label re-runs it) as the read-only `recoverable-check` role: it plans the base and the head side by side on a local backend (an override file replaces the `s3` backend, because `plan` fails after `init -backend=false`), an empty state and `-refresh=false`, passes the head commit time as `--as-of` and the base commit's checkout as `--base ../base` (so a pull request cannot change the Policies, SLO targets, cost model or Impact Tolerances that judge it; `test.yml` still runs `conftest verify` on the pull request's own `policies/`). The workflow needs the repository variable `AWS_CHECK_ROLE_ARN` ([checklist](ci-secrets-checklist.md#aws-identity)). Because a `pull_request` run takes this workflow file from the merge commit and the code from the head, an open pull request whose head predates `--base` fails until it is rebased. Only a real pull request proves the workflow end to end.

### Change Forecast Record

`uv run recoverable forecast --merge-commit SHA --base-plan PATH --head-plan PATH --as-of TIME [--repo OWNER/REPO] [--base DIR] [--catalog PATH] [--controls DIR] [--ledger-out DIR] [--checkout DIR]` writes one Change Forecast Record to `--ledger-out` (default `evidence/ledger`), or nothing. It needs `GITHUB_TOKEN` (API root: `GITHUB_API_URL`) and `--repo` or `GITHUB_REPOSITORY`. The pull request is the merged one whose `merge_commit_sha` is `SHA`; the change is read from the plans and `--base` exactly as `check` reads it and scored by the same code, so the record's `forecast` equals the check's Forecast for the same plans and base. `base_commit` is the first parent of `SHA` from the API, `labels` the pull request's labels, `checked_head` the `head_sha` of the latest completed `resilience-check.yml` run, by `updated_at`, on the pull request's head branch for one of its commits (null when none), and `input_versions` the Git blob id of each file under the `--base` forecast inputs, keyed by path. `--as-of` is required. It writes nothing and exits 0, saying so, when `SHA` is not the merge commit of a pull request, when the change has no Forecast (only `_platform` or untagged resources, or no tier data), or, with a `::warning::` line, when `SHA` is one commit of a rebase merge (its first parent belongs to the same pull request). A missing token or repository, an API failure or an unusable input exits 1 naming the cause.

A merge is recorded when a `forecast` record committed under `evidence/ledger` on `origin/main` has it as `merge_commit`; file names, the working tree and unpushed commits do not count. Just before writing, `forecast` fetches `main` from `origin` into `origin/main` in the `--checkout` directory (default `.`), and writes nothing, exiting 0, when the merge is already recorded there, so a second writer cannot add another permanent record once the first has pushed. A failed fetch, no `origin` remote, a shallow clone or an unreadable ledger file on `origin/main` exits 1 with nothing written.

`uv run recoverable forecast pending [--repo OWNER/REPO] [--checkout DIR]` prints the merges that still need a record: one full SHA per line on stdout, oldest first, and nothing else. It walks the first-parent history of `origin/main` back to, and including, the commit that added `.github/workflows/forecast.yml`, and lists each unrecorded commit that is the `merge_commit_sha` of a merged pull request (squash merges and merge commits; direct pushes are left out, and a multi-commit rebase merge lists its last commit, for which `forecast` warns and writes nothing). It does not fetch, commit or write, so fetch first. A merge with no Forecast stays listed on every run. It needs the same token and repository as `forecast`. A missing one, an API failure, a shallow clone, no `origin/main`, a workflow file that was never added or an unreadable ledger file exits 1 naming the cause, with nothing on stdout.

### Redis fallback comparison

`uv run recoverable forecast --what-if [DIR] [--base DIR] [--catalog PATH]` writes `DIR/redis-fallback-forecast.json` (default `DIR`: `what-if`): what a `redis` fallback would save on Make a payment. No Experiment has measured such a fallback, so nothing here is evidence and nothing is added to the Evidence Ledger. `DIR` holds four committed, hand-written inputs:

- `redis-fallback.jsonl`: one hypothetical Experiment Record targeting `redis`, with a passed Result. Its Disruption Duration is the slowest measured passing recovery at `as_of`, and it stamps no Control.
- `base-plan.json` and `head-plan.json`: two small plans that differ only in the `redis` `node_type`, an in-place update.
- `as_of`: the pinned time the change is scored at.

Both sides are scored by the same code as the Resilience Check, once with the ledger alone and once with the hypothetical record laid over it, so the with-fallback side has `redis` Passing and can have a lower Change Risk Tier, failure probability and weights. The difference is the expected cost without less the expected cost with, taken at the low inputs and at the high inputs. It needs Conftest and no AWS or GitHub access, and it takes no `pending`, `--merge-commit`, plans or `--as-of`. The same files give the same bytes; Experiment Records after `as_of` change nothing, while a change to `cost-model.yaml`, `policies/`, `state/observed.json` or `services.yaml` can, so run it again and commit the result (`make demo` does). It exits 1 naming the path, writing nothing, for a missing or malformed input, or when a ledger `redis` record at or before `as_of` is newer than the hypothetical one.

`recoverable report` reads the comparison (`--fallback`, default `what-if/redis-fallback-forecast.json`) into the export's `fallback` field, labelling the with-fallback duration `hypothetical`; the dashboard's Forecasts view shows it above the records. A missing file gives `fallback: null`, a malformed one exits 1 naming it, and no other exported field depends on it.

### Automatic forecast backfill

After applying bootstrap, complete the [forecast checklist](ci-secrets-checklist.md#forecast). No deployed estate is needed. Each push to `main` starts a full reconciliation. To recover a missed push or retry a failure, run `gh workflow run forecast.yml --ref main`. The compute job plans each pending merge and its first parent from empty local state with the PR planner. The merge committer time in UTC supplies `--as-of`. Only candidate records cross into the publication job.

Read the job summaries for counts, failed SHAs and elapsed time. A failed plan leaves that SHA pending and turns the run red even when other records publish. A shared failure such as a failed API call stops publication. Fix the cause and dispatch again. A CLI warning or a merge without a Forecast needs no repair. Publication checks fresh main for duplicates before committing and after each rebase. After a conflict or five lost pushes, inspect main before retrying. Pages rebuilds only after a push.

Only publication joins `repo-writer`. Another writer can replace a queued job even with cancellation of running jobs disabled. Check Actions for canceled runs. For a missing SLI day, run `gh workflow run sli.yml --ref main -f day=YYYY-MM-DD` with that completed UTC day. For a displaced Experiment, confirm it never ran and the estate is still up, then dispatch `experiment` on main with the original inputs. If it started, inspect the run and verify rollback before deciding whether to repeat it.

### Run an Experiment

Operator only, on the deployed estate with exported AWS credentials: `make experiment COMPONENT=card-network [VARIANT=redis-forced-abort]` (the guarded wrapper around `uv run recoverable experiment COMPONENT [--variant NAME]`). The entry is `--variant` if given, else COMPONENT, and its `target_component` must be COMPONENT. The command reads the API address (the load balancer `recoverable-demo`) and every tag from AWS, refuses unless the Component and each resource of the entry carry `recoverable:demo=true`, runs the Experiment, writes one record to `evidence/ledger`, and regenerates the Runbooks of the Business Services in the Blast Radius. A Failed Result still exits 0; refusal, a missed baseline and AWS errors exit 1, and an interrupt or SIGTERM rolls the fault back and exits 130 with no record. If only the Runbook step fails (or is interrupted) the record is kept: run `recoverable runbooks`. Nothing is committed or pushed. The `experiment` workflow (Actions → Run workflow, `experiments` environment) does the same with the `recoverable-experiment` role and then commits and pushes the record and Runbooks to `main` (see `docs/ci.md`).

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
cd PATH_TO_CHECKOUT_UNDER_TEST
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity   # confirm the role ARN before deployment
make demo-up
RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_sample_payments.py -k live_catalog_probes_preserve_ordinary_balance
make demo-down
```

### Evidence Ledger guard and schemas

Files under `evidence/ledger` and `slo/sli` are append-only. Before pushing a commit that adds one, run `uv run recoverable ledger-guard --base origin/main` (after fetch and rebase) and push only if it exits 0. `schemas/record.schema.json` describes a ledger file; regenerate it with `uv run recoverable schemas` after changing a record model. Details and exit codes are in [`docs/ci.md`](ci.md).

`uv run recoverable slo harvest --day YYYY-MM-DD` reads that UTC day's completed `resilience-check` runs from the Actions API (`GITHUB_TOKEN`, `GITHUB_API_URL`, `--repo` or `GITHUB_REPOSITORY`) and writes `slo/sli/<day>.jsonl` with a latency and a success point per run and one `evidence-freshness` point (good when `core.status` finds no Stale Critical Dependency in `--graph`, `--catalog` and `--ledger` as of the day's end), so a day with no runs still has one; it exits 1 and leaves the file alone if one exists. The `sli` workflow (`.github/workflows/sli.yml`) runs it daily at 00:17 UTC for the previous day, or by dispatch with a `day`, then commits the file to `main` and rebuilds Pages; it does nothing if that day's file is already on `main`, and uses no AWS role or secret ([`docs/ci.md`](ci.md)).

## Live procedures

Operator only, against the estate of the current working session.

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

### FIS experiment templates

`infra/estate/fis_experiments.tf` adds one tagged FIS template per `adapter: fis` entry in `experiments.yaml` (stop one task, force a Postgres failover, and the redis blackhole plus an 8-minute forced-abort variant). All run as the role `recoverable-fis-experiment`; `make experiment COMPONENT=<name>` starts one. The first FIS experiment in an account creates a service-linked role, so the operator needs `iam:CreateServiceLinkedRole`.

### Operator task-loss check

From the checkout under test, bring up the estate once for the session and run
payment requests while stopping one API task. The loop records HTTP statuses;
inspect `/tmp/recoverable-task-loss.log` for the duration and extent of any blip.
Each request uses a distinct key. The operator runs the stop command.

```sh
cd PATH_TO_CHECKOUT_UNDER_TEST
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

### Trace export verification

During the shared live session, run the following from the checkout containing this branch. The live test sends synthetic payment and balance traffic for one minute, then reads the disposable trace bucket and checks service identities, UTC partitions and datastore peer addresses, including the planted payments-to-postgres connection.

```sh
cd PATH_TO_CHECKOUT_UNDER_TEST
aws login --profile default
export AWS_PROFILE=recoverable-terraform
aws sts get-caller-identity
make demo-up
RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_tracing.py -k live_exported_trace_edges
# Keep the estate up for other live checks in this session.
make demo-down
```

The collector writes OTLP JSON to the private, disposable bucket named by `terraform -chdir=infra/estate output -raw trace_bucket_name`. Collector errors appear in each service's CloudWatch log group under the `otel-collector` stream prefix. Teardown removes the objects and bucket; the existing teardown check runs afterward.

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

## Local checks

`make ci-local` runs the credential-free checks, ruff and ty among them; gitleaks runs locally when installed. `make test-live` is reserved for operator-run live tests. Terraform formatting and validation can be checked with `terraform fmt -check -recursive` and `terraform validate` in each initialized layer.
