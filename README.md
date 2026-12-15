# Recoverable

[![test](https://github.com/Dillon-Based/recoverable/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Dillon-Based/recoverable/actions/workflows/test.yml)

**Recovery plans generated from real infrastructure, proven by fault injection and filed as audit evidence, on every change.**

Most recovery plans are documents someone wrote once. They drift with every deploy, they are rarely tested against a real failure, and the evidence that they work is assembled by hand before an audit. Recoverable derives the plan from the running estate, tests it, and records the result:

1. **Discover.** Read Terraform, OpenTelemetry traces and AWS Resource Explorer to build a dependency graph for each Business Service, flagging calls the infrastructure code never declared and resources it does not manage.
2. **Generate.** Write a Runbook for each Business Service from that graph: every Critical Dependency, its recovery steps, and when it was last proven to recover.
3. **Prove.** Inject real faults with AWS Fault Injection Service (task loss, a Multi-AZ database failover, a network blackhole, a third-party outage), measure how long each Business Service was disrupted against its Impact Tolerance, and append the Result to an Evidence Ledger mapped to DORA, UK PRA/FCA and NIST CSF 2.0 controls.
4. **Check every change.** On each pull request, plan the base and head Terraform and comment with the Runbook diff and any new untested dependency, concentration risk or policy-as-code finding, before anything is deployed.

```mermaid
flowchart LR
    D[Discover<br/>Components and Dependencies] --> R[Runbook<br/>per Business Service]
    R --> E[Experiment<br/>inject a fault]
    E --> L[Evidence<br/>ledger record]
    L --> C[PR check<br/>Resilience Check comment]
    C -.->|the next change| D
    L -.->|status and Coverage| R
```

**See it working**

- [Live dashboard](https://dillon-based.github.io/recoverable/) and [report](https://dillon-based.github.io/recoverable/report/): Coverage, Dependency Status, Impact Tolerance against measured disruption, and Concentration Risks, rebuilt from `main` by `pages.yml` ([setup](docs/ci.md#pagesyml-the-published-site)).
- [Example pull request](https://github.com/Dillon-Based/recoverable/pull/31): adding one service behind the API produces a Resilience Check comment with two Runbook diffs, Untested Dependencies, a new Concentration Risk and three policy findings.
- [Generated Runbook](runbooks/make-a-payment.md) for the Make a payment Business Service, and the [Experiment Record](evidence/ledger/2026/20261211T192118Z-experiment-01M9K8PZZNJ4VHST8E67NQYBN5.jsonl) behind its one Failing dependency.
- Control Maps for [DORA](controls/dora.yaml), [PRA/FCA](controls/pra-fca.yaml) and [NIST CSF 2.0](controls/nist-csf-2.0.yaml), each mapping citing the regulation text it was checked against.

**How it was built.** The project was built with AI-assisted tools: Claude Code wrote the code and tests, story by story under the BMad method. I directed the work, from the brief to the scope and acceptance criteria of each story and the review of each pull request, and ran every live AWS step myself.

## What it found

The sample estate is a small payments system on AWS: three ECS Fargate services behind a load balancer, a Multi-AZ RDS Postgres, a single-node ElastiCache Redis and a stubbed card network. It serves two Business Services, Make a payment and View balance, each with an Impact Tolerance of 50 seconds (scaled down so that an Experiment takes minutes, not hours). Two weaknesses are built in on purpose, of the kind a hand-written plan misses. Recoverable found both.

- **A hidden coupling.** `payments-svc` reads `postgres` directly for a daily-limit check. No Terraform reference ties the two together, and the database's security group admits the whole VPC rather than named services. Discovery saw the call in the traces, found no Declared Dependency to match it, and flagged it as a hidden coupling in [the graph](state/graph.json).
- **A single point of failure.** Redis is one node, and `payments-svc` has no fallback. A one-minute network blackhole stopped payments for 60.7 seconds, over the 50-second tolerance. That Result is Failing, so Make a payment reports Coverage of 5/6 and its Runbook says which dependency is the gap.
- **What held up.** A Multi-AZ Postgres failover disrupted payments for 23 seconds and balances for 18, inside tolerance. Stopping a task in any service disrupted nothing, because each runs two. A card-network outage disrupted nothing either: payments are accepted as `pending_authorization` and settled when the network returns.
- **Concentration risk.** `api`, `ledger-svc` and `postgres` are critical to both Business Services, so one fault in any of them disrupts both.

These figures come from the 2026-12-11 Experiments. The SQL queries under "Ask the ledger" below recompute them from the ledger.

## The Resilience Check on a pull request

Infrastructure changes are where resilience is lost quietly, so the check runs on every pull request. It plans the base and the head commit with Terraform (empty state, no refresh, under a read-only AWS role), builds both dependency graphs, and keeps one pull request comment up to date. In [PR #31](https://github.com/Dillon-Based/recoverable/pull/31), a new `config-svc` behind the API adds an untested dependency to both Business Services. From its comment:

```diff
-5/6 Critical Dependencies are Passing.
+5/7 Critical Dependencies are Passing.
 ...
+- `config-svc`
+  - Dependency Status: Untested
+  - Recovery steps:
+    1. No recovery steps are written for `config-svc` yet.
```

```text
- `concentration-risk-new-or-widened` (advisory): new Concentration Risk config-svc: make-a-payment, view-balance
- `coverage-below-80` (advisory): Business Service make-a-payment has Coverage 5/7 (71%), below 80%
- `coverage-below-80` (advisory): Business Service view-balance has Coverage 3/4 (75%), below 80%
```

- **Policies as code.** Five Rego policies, run by Conftest and each with its own tests, in `policies/`: Coverage below 80%, a new or widened Concentration Risk, a catalog entry with no Probe or Impact Tolerance, an untagged resource, and an added Third-Party Component. Every one ships as advisory. A policy promoted to `gating` fails the check.
- **A change cannot loosen its own rules.** The check judges the pull request with the base commit's policies, SLO targets and evidence, not the ones the pull request carries.
- **Error budgets.** The comment also names any pipeline SLO whose error budget is spent, under the [error budget policy](docs/error-budget-policy.md).

## Capabilities

| Capability | In Recoverable |
| --- | --- |
| Recovery plans from real state | Runbooks are a pure function of the dependency graph and the Evidence Ledger, and are never edited by hand. The same inputs give byte-identical files. They are regenerated after every Discovery and Experiment and diffed on every pull request. |
| Risk from configuration, topology, telemetry and change | Terraform plans and state give the Components and Declared Dependencies, OpenTelemetry traces give the Observed Dependencies, Resource Explorer finds resources outside Terraform, and each pull request's plans show what the change would do. |
| Graph analytics | Blast Radius, Critical Dependencies, Concentration Risks and hidden couplings, computed in Python and cross-checked by the same questions asked in Cypher on Neo4j. |
| Drift detection | Unmanaged Resources (in the account but not in Terraform state), hidden couplings (observed but not declared) and Stale evidence (a latest Result more than 90 days old). |
| Resilience testing against Impact Tolerances | Synthetic Probes run every second during a fault. Disruption Duration runs from the first failed Probe to the first of three consecutive successes. An Experiment that has not recovered by twice the strictest tolerance (10 minutes at most) is aborted and rolled back. |
| Auditable evidence | Each Discovery and Experiment appends a schema-validated record stamped with the Controls it evidences; a Discovery Record carries the SHA-256 of the graph it produced. CI rejects any change to, or deletion of, a committed record anywhere in git history. |
| Regulatory mapping | DORA Articles 24, 25 and 28, the PRA Operational Resilience Part and FCA SYSC 15A, and NIST CSF 2.0 `ID.AM` and `RC.RP`. Each mapping cites the source text and the date it was checked. |
| Exceptions with reasons | A Business Service can exclude a Component it never calls, or mark a Dependency non-critical, only with a written reason in the catalog, so every exception stays reviewable. |
| SRE for the tool itself | Pipeline SLOs for check latency, check success and evidence freshness, measured by a daily SLI harvest and reported on the dashboard and in the pull request comment. |

## Security

- **No long-lived cloud keys.** GitHub Actions assumes AWS roles through OIDC, and each trust policy matches GitHub's immutable subject claim (`owner@id/repo@id`), so a renamed or re-created repository cannot inherit the access.
- **Least privilege per job.** The pull-request role may make two EC2 describe calls and nothing else. It has no access to Terraform state, because pull-request code runs under it and the state holds the database password. The Experiment role acts only on resources tagged `recoverable:demo=true`, and only from the `experiments` GitHub environment, which deploys from `main` alone.
- **Guardrails on fault injection.** The runner targets exactly one Component per Experiment. It refuses unless that Component and every resource the fault touches carry the demo tag, and it rolls the fault back on an interrupt.
- **IAM checked, not assumed.** `scripts/simulate_iam.py` asks the IAM policy simulator what the deployed roles may do, and saves every decision as evidence.
- **Supply chain.** Every action is pinned to a commit SHA, and only the two workflows that commit to `main` keep their checkout credentials. gitleaks scans the full git history on every pull request. The database password is generated into an SSM SecureString and reaches the service as an ECS secret, so nothing secret is in the repository.
- **Architecture enforced in CI.** Import contracts keep the core free of AWS, HTTP and subprocess calls, and allow only one module to build evidence records and only one to write them.
- **Clean teardown.** `make demo-down` ends with a read-only sweep of the region that lists anything billable left behind.

## Design

- **Functional core, adapters at the edge.** `src/recoverable/core` holds the graph, Runbook, status, evidence, disruption, check and SLO logic as pure functions. `adapters` hold every call to AWS, Terraform, GitHub, Conftest, Neo4j and DuckDB, and `cli` wires them together.
- **Deterministic outputs.** Runbooks, the report and the pull request comment take an explicit `--as-of`, so a rerun on the same inputs reproduces them exactly and a diff shows only real change.
- **Independent cross-checks.** The graph answers are recomputed in Cypher and the ledger answers in SQL, and tests fail if either disagrees with the Python.
- **Decisions written down.** A [glossary](GLOSSARY.md) fixes the domain terms used in code, docs and the dashboard. Three ADRs record the key calls: [dependencies are critical by default](docs/adr/0001-dependencies-critical-by-default.md), [Experiments target Components](docs/adr/0002-experiments-target-components.md), and [how Unmanaged Resources are matched](docs/adr/0003-unmanaged-resources-match-state-and-drop-deleted-index-entries.md).

| Area | Tools |
| --- | --- |
| Languages | Python 3.12 (pydantic, Jinja2, boto3), TypeScript, SQL (DuckDB), Cypher (Neo4j), Rego (Conftest) |
| Infrastructure | Terraform; AWS ECS Fargate, Application Load Balancer, Cloud Map, RDS Multi-AZ, ElastiCache, SSM, S3, Resource Explorer |
| Faults and telemetry | AWS FIS with the SSM-agent sidecar, OpenTelemetry Collector exporting to S3, CloudWatch Logs |
| Delivery | GitHub Actions with OIDC, GitHub Pages, gitleaks |
| Testing | About 1,600 pytest tests, all but 15 operator-run live tests running on every pull request with no AWS credentials; `terraform test` with mock providers; Vitest and Playwright for the dashboard |

## Ask the ledger

The Evidence Ledger is plain JSON Lines in git, so the questions an auditor or a risk lead asks can be answered in SQL. Four saved queries live in `sql/queries/`. `recoverable sql` runs one with an in-memory DuckDB straight over the record files: there is no database to start or load, it needs no AWS credentials and it writes nothing. The SQL is an oracle that checks the Python that owns each answer, and it never feeds a published output: the report, the dashboard export, the Runbooks and the Resilience Check do not read it, which `lint-imports` enforces.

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
control                status       latest_recorded_at
dora:Art.24            No Evidence
dora:Art.25            No Evidence
dora:Art.28            No Evidence
nist-csf-2.0:ID.RA-07  No Evidence
nist-csf-2.0:RC.RP     No Evidence
pra-fca:PRA-OR-5.1     No Evidence
pra-fca:SYSC-15A.5.3   No Evidence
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

## Try it

Without AWS, from a clone (needs Python 3.12 with `uv`, and Conftest 0.71.1 for the policy tests):

```sh
uv sync --locked
make test                                                    # the pull-request suite, no AWS credentials
uv run recoverable sql coverage --as-of 2026-12-12T00:00:00Z  # ask the committed ledger a question
uv run recoverable runbooks --out /tmp/recoverable/runbooks   # regenerate the Runbooks from the committed graph and ledger
uv run recoverable report --out /tmp/recoverable/site         # build the report, then open /tmp/recoverable/site/index.html
```

On AWS, `make demo` runs the whole loop: it deploys the estate, sends Probe traffic, runs Discovery, regenerates the Runbooks, runs every Experiment and builds the site. `make demo-down` removes the estate and checks that nothing billable is left. Setup, credentials and every live procedure are in the [operator guide](docs/operator-guide.md).

## Scope

Recoverable is deliberately small: one AWS account and region, six Components, two Business Services, and tolerances in seconds rather than hours. Experiments run only when the operator starts one, locally or from a manually triggered workflow, never in CI, and every shipped policy is advisory. The [project brief](docs/brief.md) lists what comes next, including cyber scenarios (ransomware restore from immutable backups, fleet-wide secret rotation, certificate expiry), vendor exit tests, Impact Tolerances as burn-rate alerts, and FFIEC, Basel and U.S. Interagency Sound Practices alongside the current frameworks.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/recoverable/` | The tool: `core` (pure logic), `adapters` (AWS, Terraform, OpenTelemetry, GitHub, Conftest, Neo4j, DuckDB) and `cli` |
| `infra/` | Terraform: `bootstrap` (state bucket, OIDC roles, budget alert, Resource Explorer index) and `estate` (the payments system and FIS templates) |
| `sample-app/` | The payment services the estate runs |
| `services.yaml`, `experiments.yaml` | The service catalog and the Experiment definitions |
| `policies/`, `controls/` | Rego policies with their tests, and the Control Maps |
| `evidence/ledger/`, `runbooks/`, `state/` | The append-only Evidence Ledger, the generated Runbooks and the dependency graph |
| `slo/` | Pipeline SLOs and the daily SLI points |
| `sql/queries/`, `graphdb/queries/` | The saved DuckDB and Cypher queries |
| `dashboard/` | The TypeScript dashboard published to GitHub Pages |
| `docs/` | The brief, ADRs, CI, error budget policy and the operator guide |

## Further reading

- [Project brief](docs/brief.md): the problem, the users, the scope and the success criteria
- [Glossary](GLOSSARY.md): the domain terms
- [Operator guide](docs/operator-guide.md): running the estate and the reference for every command
- [CI](docs/ci.md): what each workflow proves and the append-only ledger guard
- [Tests](tests/README.md): the test strategy, markers and fixtures
