# Tests

pytest 9.2 on Python 3.12, managed by uv. Everything here runs without AWS
except tests marked `live`. The test strategy, risk register and the P0–P3
scenario list are in `_bmad-output/test-artifacts/test-design/`.

## Setup

```bash
uv sync --locked          # creates .venv with Python 3.12 and the dev group
```

The check CLI tests also need Conftest 0.71.1 on PATH (`brew install conftest`); `make policy-test` runs `conftest verify --policy policies`.

`cp .env.example .env` is needed only for live verifications.

## Running

| What | Command |
| --- | --- |
| Everything that runs on a PR (default excludes `live`) | `make test` or `uv run pytest -n auto` |
| P0 only, stop at first failure | `make test-p0` |
| One priority band | `uv run pytest -m "p1 and not live and not graphdb"` |
| One file / one test | `uv run pytest tests/test_repo_guards.py -k shallow` |
| Debug a failure | `uv run pytest -x --pdb -p no:xdist tests/...` |
| Coverage | `uv run pytest --cov --cov-report=term-missing` |
| Import contract (AD-1) | `make lint-imports` |
| Formatting and lint rules (ruff) | `make lint`; `make format` applies the safe fixes |
| Type check (ty) | `make typecheck` |
| Live verifications, after `make demo` | `make test-live` (sets `RECOVERABLE_LIVE=1`; records results, see below) |
| Graph-database tests (local Neo4j in Docker) | `make graphdb-up`, `make test-graphdb`, `make graphdb-down` |
| Mirror PR CI locally | `make ci-local` |
| Regenerate `schemas/` after a model change | `uv run recoverable schemas` |
| Check a ledger change before pushing | `uv run recoverable ledger-guard --base origin/main` |

`addopts` in `pyproject.toml` adds `-m "not live and not graphdb"`. A later `-m` on the command
line replaces it, so always write `and not live and not graphdb` when you select by priority.
`conftest.py` skips `live` tests anyway unless `RECOVERABLE_LIVE=1`, so a
mistaken selector can never reach AWS.

## Markers

Every test carries exactly one priority marker; `--strict-markers` rejects typos.

| Marker | Meaning | Gate |
| --- | --- | --- |
| `p0` | Critical: guardrails, determinism, ledger integrity | 100% pass; runs first in PR CI with `-x` |
| `p1` | High | ≥95% pass, each failure triaged in writing |
| `p2` | Medium (Tiers 2–3) | ≥90% pass |
| `p3` | Low | best effort |
| `live` | Needs the deployed estate and operator credentials | never in CI |
| `graphdb` | Needs Neo4j (`make graphdb-up` locally, a service container in CI); fails, never skips, when it is absent | outside the default selection; CI job `graphdb` runs `make test-graphdb` against a Neo4j service container |
| `covers("5.2:AC-3", ...)` | The acceptance criteria the test establishes, as `<epic>.<story>:<AC-n\|verify>` | traceability only; never selects or skips. `conftest.py` rejects a malformed id at collection |

### Tracing a test to its criterion

Mark a test with the criteria its assertions establish, not every criterion it touches:
`@pytest.mark.covers("5.2:AC-3")`. The id is the story ref and the criterion's local id
from its plan (`AC-n`), or `verify` for a story whose ticket has only a `verify` line. Vitest
and Playwright titles carry the same ids as a prefix: `it("[8.5:AC-2] lists both Business
Services", ...)`. Find a criterion's tests with `grep -rn '5.2:AC-3' tests dashboard`. The
traceability trace still reads each test's assertions; a marker makes the lookup exact, it is
not evidence by itself.

### Live results for the trace

`make test-live` passes `--live-results`, which writes each live test's outcome once per
criterion it `covers` into `_bmad-output/test-artifacts/live-verification-results.json` of the
main checkout (override with `make test-live LIVE_RESULTS=path`). That is the file the
traceability trace reads as live evidence. Status is `pass`, `fail`, `blocked` (setup failed,
e.g. no estate) or `skipped`. A re-run replaces the records of the tests it ran and keeps the
rest. Each record carries the commit it observed; the trace counts only a `pass` at the commit
it traces, so redeploy, re-run and re-trace together. Run from a clean tree: with uncommitted
changes the producer notes it, and records carry no SHA so the trace will not count them.
Pass `--live-results=PATH` with `RECOVERABLE_LIVE=1` to record a targeted run. A live test with no
`covers` marker runs but is not recorded; the run lists it.

`make demo` and `make demo-down` also write to this manifest. Start with a clean checkout
and use the same checkout, commit, estate and `LIVE_RESULTS` path for both commands.
The recorder verifies the deployed ALB Probes, Discovery graph and stamped record,
the report, and the calibration results when a completed RDS failover is observed.
Teardown supplies the clean estate check and bootstrap bucket evidence, and records
trace-bucket removal if it observed exported traces beforehand. The combined
`7.6:verify` result stays blocked until the matching teardown passes. The
`.demo-session.json` sidecar holds the pending demo; keep it until teardown.
Demo-generated state, Runbooks and new ledger files do not invalidate the starting SHA.
The recorder preserves the command's exit status and keeps other producers' rows.

## Layout

```text
tests/
  conftest.py         fixtures: repo_root, graph_json, repo_map (the Control Map in controls/), as_of (fixed UTC instant), new_id (deterministic ULIDs); live guard
  builders.py         test-data builders with overrides (services.yaml / graph.json shapes, Control links, Results) and shared domain values
  support/            pure helpers the fixtures wrap: ids.py, git_repo.py, repo_guards.py, plans.py, otlp.py, ledger_sql.py
  fakes/              Experiment port doubles (fake injector, clock, scripted Probes, tag reader); B-2
  fixtures/           scrubbed corpus from `make fixtures` (plan JSON, state, OTLP); B-1, epic-sample-estate
    controls/         an extra Framework file, to show that adding one is data only
    discovery/        hand-written plan with its peer table, OTLP traces and the expected graph.json
    experiment/       a ledger holding one Experiment Record
    graph/            the graph.json that record tests build from
    ledgers/          hand-written fixture ledgers, one root per case; see fixtures/ledgers/README.md
  test_experiment_script.py  `scripts/experiment.sh` with git and uv stubbed (`make experiment`)
  core/ adapters/ cli/   tests for the matching src/recoverable/ packages
  sql/                saved queries in sql/queries/ against the ledger owners' own parsing; conftest.py holds their `run` and `merged` fixtures
  test_repo_guards.py P0-002 ledger append-only history; P1-024 fixture scrub
  test_ledger_envelope.py  every ledger file against schemas/record.schema.json and the model
  test_support.py     reference examples: fixtures, parametrize, builder overrides
```

Mirror the source tree: a test for `recoverable.core.graph` goes in
`tests/core/test_graph.py`.

## Patterns

- **Pure function, then fixture.** Put logic in `tests/support/` or `builders.py`
  as plain functions; `conftest.py` only wires them in. Helpers return data;
  assertions stay in the test body.
- **Builders with overrides.** `builders.business_service("view-balance", impact_tolerance_s=30.0)`
  states what matters for this test and nothing else. Builders return dicts; the
  `services.yaml` / `graph.json` ones switch to `recoverable.core.model` types
  when those land, with the same signatures.
- **Determinism.** No `datetime.now()`, `random` or real ULIDs in tests: use
  `as_of` and `new_id`. The core takes both as arguments (AD-1, AD-5), so two
  runs must be byte-identical.
- **Isolation.** Write only under `tmp_path`. That is what makes `-n auto` safe.
  Never write into the repo from a test.
- **No hard waits.** Poll a condition with a deadline; never `time.sleep`
  (enforced, see below).
- **Name domain literals.** Use `builders.STARTING_IMPACT_TOLERANCE_S`, not a
  bare `180`, so a decision change touches one line.

## Lint and type exceptions

The rules live in `pyproject.toml` under `[tool.ruff]` and `[tool.ty]`. A deliberate
exception names its rule and says why on the same line, `# noqa: S701 - Runbooks are
Markdown, not HTML`, so a reviewer sees the reason next to the code. ty suppressions name
ty's rule, `# ty: ignore[invalid-argument-type]`: ty reads the code in a mypy-style
`# type: ignore[arg-type]` as one of its own rules, so that comment suppresses nothing.

## Write-time enforcement

`.claude/hooks/tea-enforce.cjs` runs on every Claude Code write (`--pre`,
`--post`, `--stop`, registered in `.claude/settings.json`). For Python test
files matching `.tea/enforce-config.json` `testGlobs` it blocks, among others:

- **H1** hard waits (`time.sleep`)
- **H5** test files over 1000 lines
- **C3** tautological assertions (`assert 1 == 1`)

The rules and their severities are rows in the `bmad-tea-test-review` criteria
registry; the hook only applies them. Do not edit the hook: its sha256 is
pinned in `hookSha256`, and `--stop` warns on a mismatch. To turn a rule off
for this project, add its id to `disabledRules` in `.tea/enforce-config.json`
and state the reason in the commit message.

## CI

`.github/workflows/test.yml` runs on every pull request and push to `main`,
with no AWS credentials: the schema drift check, P0 fail-fast, then all non-live
tests in parallel with coverage and JUnit; separate jobs run `lint-imports`, ruff and
ty, and gitleaks over full history. See `docs/ci.md`.

## Troubleshooting

- `PytestUnknownMarkWarning` / "not found in markers": add the marker to
  `pyproject.toml` or fix the typo; strict markers are deliberate.
- `ShallowHistoryError`: the ledger guard needs full history. Locally run
  `git fetch --unshallow`; in CI keep `fetch-depth: 0`.
- `ModuleNotFoundError: tests`: run pytest from the repo root (`pythonpath = ["."]`).

## Knowledge base

TEA fragments applied: `fixture-architecture.md` (pure function → fixture),
`data-factories.md` (overrides, named domain literals), `test-quality.md`
(determinism, isolation, explicit assertions, length limits).

## Terraform fixture scrubbing

Use `recoverable.core.fixture_scrubber.scrub_terraform_json` on parsed Terraform
plan/show or state JSON before writing a fixture. It returns a new structure,
replaces sensitive values and known copies with `[REDACTED]`, and replaces
12-digit account IDs in keys and values with `000000000000`. Key collisions are
retained with numbered suffixes. The fixture guard recognizes Terraform parallel
sensitivity masks, state `sensitive_attributes` paths, and `random_password`
results, and reports JSON pointers without secret values. It also checks the
existing credential patterns and account IDs in text. Arbitrary unmarked secrets
cannot be reliably identified; fixture producers must inspect their inputs.

### Reproducing the estate plan fixture

`tests/fixtures/estate/empty-plan.json` comes from an empty-state Terraform
plan using mock providers, so no AWS estate or credentials are needed. Terraform
1.7 or newer is required for provider mocks; initialize the pinned providers first.
The mock provider leaves inherited `tags_all` and deployed addresses unknown.
Tests check explicit planned tags alongside provider defaults and endpoint
expressions. Source hashes bind the fixture to its Terraform inputs; regenerate
it after changes to those inputs. The fixture includes the provider schema's
list of taggable resource types rather than the full schema.

```sh
terraform -chdir=infra/estate init -backend=false
terraform -chdir=infra/estate test -json -verbose > /tmp/recoverable-plan-test.json
uv run python scripts/scrub-estate-plan.py /tmp/recoverable-plan-test.json tests/fixtures/estate/empty-plan.json
uv run pytest tests/test_estate_terraform.py tests/test_repo_guards.py tests/test_fixture_scrubber.py
```

Inspect the input and run the fixture guard before committing regenerated data.


### Balance checks

Run `uv run pytest tests/test_sample_payments.py` for the local HTTP and SQL balance checks. For the deployed estate, from the checkout under test, the operator runs `make demo-up`, then `RECOVERABLE_LIVE=1 uv run pytest -m live tests/test_sample_payments.py -k live_balance_and_synthetic_isolation`. Run `make demo-down` at the end of the shared session.

The PostgreSQL migration test runs when `RECOVERABLE_TEST_POSTGRES_DSN` points to a disposable local database and `psycopg` is installed. For example: `RECOVERABLE_TEST_POSTGRES_DSN=postgresql://postgres:test@127.0.0.1:55433/postgres uv run --with 'psycopg[binary]==3.3.9' pytest tests/test_ledger_database.py`. The test creates and drops its own schema.
### Reproducing the bootstrap plan fixture

`tests/fixtures/bootstrap/empty-plan.json` is made the same way and holds the
full JSON of both CI role policies. Regenerate it after any change to
`infra/bootstrap`; `-backend=false` and the mock provider keep this away from
the real bootstrap state and from AWS.

```sh
terraform -chdir=infra/bootstrap init -backend=false
terraform -chdir=infra/bootstrap test -json -verbose > /tmp/recoverable-bootstrap-test.json
uv run python scripts/scrub-estate-plan.py /tmp/recoverable-bootstrap-test.json tests/fixtures/bootstrap/empty-plan.json bootstrap
uv run pytest tests/test_bootstrap_terraform.py tests/test_repo_guards.py
```

`tests/test_iam_live.py` asks the IAM simulator about the applied roles. It
needs the bootstrap layer and operator credentials, not the estate.

### Reproducing the captured fixture corpus

With the deployed estate up and its Terraform backend initialized, export AWS
login credentials as described in `docs/operator-guide.md`. Generate Probe traffic so
that the trace bucket contains an OTLP JSON object, then run `make fixtures`.
The command produces `tests/fixtures/estate/plan.json`, `untagged-plan.json`,
`state.json` and `trace.json`. Both plans use isolated empty local state and
`-refresh=false`; the deployed state and S3 objects are read only. Raw captures
are held in a private temporary directory and removed on exit. The scrubbed
corpus is scanned before publication. Inspect every output for unmarked secrets
before committing: automatic scanning cannot identify all arbitrary secrets.
The named card-network mode is a public `ok`/`fail` switch: its SSM value is
redacted in place, but copies of those common words are not treated as secrets.
If an external permission change prevents rollback, the command reports a
`.fixture-stage-*` directory containing backups for manual recovery.

```sh
make fixtures
uv run pytest tests/test_fixture_capture.py tests/test_fixture_scrubber.py tests/test_repo_guards.py
```

The operator runs deployment and teardown once per shared live session, following
`docs/operator-guide.md`. Do not check in raw state or trace captures.

### Discovery fixtures

`tests/fixtures/discovery/` is written by hand, not captured: a small
`terraform show -json` plan of the six Components whose `data_peer_components`
output is known, two OTLP JSON traces (a synthetic balance Probe, and a payment
with the planted `payments-svc -> postgres` coupling and one unknown peer) and
the `graph.json` they must give with the committed `services.yaml` at
`--as-of 2026-12-08T00:00:00Z`. The spans start five minutes before that.
`traces/` follows the shape of the estate's real export but keeps cases the
estate does not produce, such as the unknown peer.

`live-resources.json` is a hand-written Resource Explorer listing with one resource for each line of `unmanaged-exclusions.yaml`, under the scrubbed account id. A test fails if a line has no resource here or a resource is left unmanaged.

`real-export/` is captured: four traces from the deployed estate (a payment, a
balance read and both `payments-svc` worker polls), one file per service. The
database and cache hostnames are replaced with the fixture plan's, and each
trace is moved to five minutes before the same `--as-of`.

The estate corpus produced by `make fixtures` has its own OTLP export.

### Card network and pending settlement

Run `UV_CACHE_DIR=/tmp/recoverable-uv-cache uv run pytest tests/test_sample_payments.py tests/test_ledger_database.py tests/test_estate_terraform.py tests/test_demo_script.py` for offline API, migration, wiring and deployment-script checks. The PostgreSQL test is skipped unless `RECOVERABLE_TEST_POSTGRES_DSN` names a disposable local database. The API test starts the actual background retry worker and verifies recovery without another payment request; it needs permission to bind localhost ports. For the operator-run live switch check, see the card-network section of `docs/operator-guide.md`.

The trace export check is operator-run against the shared live estate: follow the login, deployment, `tests/test_tracing.py -k live_exported_trace_edges`, and final teardown commands in the Trace export verification section of `docs/operator-guide.md`. The test sends synthetic traffic for one minute and checks the exported OTLP JSON and data peer mapping. Offline tracing checks, including in-memory OpenTelemetry propagation, run with the normal non-live suite.
