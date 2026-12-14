# CI: the PR quality gate

`.github/workflows/test.yml` runs on every pull request, every push to `main`,
and on manual dispatch. It holds no AWS credentials and needs no secrets
(epic-sample-estate R11; PRD §7 "testable without AWS"). Experiments never run
in CI (PRD §5).

The workflows that reach AWS today are `aws-oidc.yml` and `experiment.yml` (below).

## Jobs

Every job runs in parallel; the PR is green only when all of them pass.

| Job | What it proves | Command |
| --- | --- | --- |
| `import contract (AD-1)` | `recoverable.core` imports no adapters, cli, boto3/botocore, httpx, ulid or subprocess; layers run cli → adapters → core | `uv run lint-imports` |
| `ruff and ty` | The Python is formatted, passes the lint rules in `pyproject.toml` (bugs, security, dead code), and `src/`, `scripts/` and `sample-app/` type-check | `uv run ruff format --check --diff .`, `uv run ruff check --output-format=github .`, `uv run ty check` |
| `pytest (non-live)` | Committed schemas match the models; P0 first, fail fast (including the ledger history guard and ledger envelope validation); then every non-live test in parallel with coverage; then executed count = discovered count | see below |
| `graph-database equivalence (Neo4j)` | The named Cypher queries in `graphdb/queries/` equal `core.graph` (P2-004, R-012) against a Neo4j Community service container, the same image as `graphdb/compose.yaml`; it fails when the database is unreachable or no `graphdb` test runs, never skips | see below |
| `secret scan (AD-15)` | No secret anywhere in git history | `gitleaks/gitleaks-action` over full history |
| `dashboard (Tier 2)` | In `dashboard/` on Node 24: the generated types match `schemas/site-data.schema.json`, the TypeScript compiles, the Vitest tests pass, and the built site loads in Chromium with only same-origin static requests (P2-016) | `npm ci`, `npm run types:check`, `npx tsc --noEmit`, `npm test`, `./scripts/build-pages.sh`, `npm run smoke` |

`pytest (non-live)` steps:

```bash
uv sync --locked
uv run recoverable schemas --check
uv run pytest -m "p0 and not live and not graphdb" -x --junitxml=test-results/junit-p0.xml
uv run pytest -m "not live and not graphdb" -n auto --cov --cov-report=xml:test-results/coverage.xml --cov-report=term --junitxml=test-results/junit.xml
uv run python scripts/reconcile_test_counts.py test-results/junit.xml "not live and not graphdb"
```

`graph-database equivalence (Neo4j)` steps, once the service container reports healthy (`cypher-shell 'RETURN 1'`):

```bash
uv sync --locked
PYTEST_ADDOPTS=--junitxml=test-results/junit-graphdb.xml make test-graphdb
uv run python scripts/reconcile_test_counts.py test-results/junit-graphdb.xml graphdb
```

The import contracts also hold the queries to oracles: no report, Runbook, check or
export module may import the graph-database adapter, `cli.graphdb` or `neo4j` (AD-3).

Checkout uses `fetch-depth: 0` because the P0-002 ledger guard reads full
`git log` history and fails on a shallow clone.

## Append-only ledger guard

Files under `evidence/ledger` and `slo/sli` may only be added. Modifying,
renaming, deleting or changing the mode or type of an existing one is a
violation, including inside a merge commit.

CI checks the whole history of `HEAD` after the fact, so a writer must check
before pushing. Run it after the last commit, fetch and rebase, immediately
before `git push`, and push only on exit 0 (the `&&` chain stops at a failure):

```bash
git fetch origin &&
  git rebase origin/main &&
  uv run recoverable ledger-guard --base origin/main &&
  git push origin HEAD:main
```

`--base` is the remote tip the push goes on top of (`origin/main` as above). A
later base skips the unpushed commits before it. The guard checks each commit in `base..HEAD`
and any staged or unstaged change, so a file added and then edited before the
push is also refused: squash the two into one commit that only adds.

| Exit | Meaning |
| --- | --- |
| 0 | Only additions |
| 1 | An existing file changed; each git status and path is listed on stderr |
| 2 | Could not check (unknown base, base not an ancestor of `HEAD`, shallow clone, not a repository, git failure); do not push |

Neither check can see commits that a force push removed from `main`, so do not
force push `main`.

## Schemas and envelope validation

`schemas/record.schema.json` is generated from the record models. After changing
a model, run `uv run recoverable schemas` from the checkout root and commit the
result; `uv run recoverable schemas --check` fails when a file is missing or
differs. `tests/test_ledger_envelope.py` validates every `.jsonl` file under
`evidence/ledger` against that schema, then against the model, which holds rules
the schema leaves out, and checks that the file sits at the record's own path.
It rejects symlinks and any other non-hidden file there.

## Quality gates

| Gate | Where it is enforced |
| --- | --- |
| P0 = 100% | P0 step, `-x`; any failure fails the job |
| P1 ≥ 95%, P2 ≥ 90% | Every test failure fails the job. CI holds the stricter line (100%); a P1 failure accepted in writing is marked `xfail(strict=True, reason=...)` with the triage link |
| No silent shrinkage | `reconcile_test_counts.py` fails when executed ≠ discovered, or when zero tests ran |
| Core stays pure | `lint-imports` |
| Ledger and SLI files are append-only | `tests/test_repo_guards.py` over full history |
| Every ledger file is a valid record | `tests/test_ledger_envelope.py` |
| Schemas match the models | `recoverable schemas --check` |
| No secrets | gitleaks |
| Core coverage ≥ 80% | **Proposed, not enforced yet.** `coverage.xml` is uploaded; add `fail_under` in `pyproject.toml` when the gate is ratified |

No step that runs tests uses `continue-on-error`, and there are no automatic
retries: the core is deterministic by design (AD-1), so a flaky test is a bug
to fix, not to re-run.

## Artifacts

`test-results/` (JUnit for P0, the full run and the graph-database run, `coverage.xml`) uploads on
every non-cancelled run, kept 30 days. These are the evidence files named in
the test design's NFR table, so they upload on success too, not only on failure.

## Deliberately not included

| Pattern | Why not |
| --- | --- |
| Sharding matrix | The whole suite runs in seconds; `pytest -n auto` parallelises inside one job. Revisit if the job passes 10 minutes |
| Burn-in loop | Backend-only suite with no browser or device surface. The dashboard's Playwright smoke test (Tier 2) is where burn-in would apply |
| Changed-files selection | The test design runs every non-live test on every PR (target < 10 min) |
| Live tests | Need the deployed estate and operator credentials; run `make test-live` after `make demo` |
| Slack/email notifications | GitHub's own failed-run notifications cover a single-maintainer repo |

## Supply chain

Every action is pinned to a full commit SHA with the release in a comment.
Checkout runs with `persist-credentials: false`. The workflow token is
`contents: read`; only the gitleaks job adds `pull-requests: read` (to list a
PR's commits). Bump pins deliberately, for example with Dependabot's
`github-actions` ecosystem.

## `aws-oidc.yml`: the AWS identity check

Manual (`workflow_dispatch`) only. It runs in the `experiments` environment,
assumes `recoverable-experiment` through OIDC with the role ARN from the
repository variable `AWS_EXPERIMENT_ROLE_ARN`, and prints the caller identity.
It changes nothing. The account id is masked only from the role assumption on:
the runner first logs the step's `with:` block, including the full role ARN, so
the logs can show the account id. Setup is in `ci-secrets-checklist.md`.

`tests/test_workflows.py` holds every workflow to this: no long-lived AWS key,
every AWS step after an OIDC role assumption in its own job, actions pinned to
commit SHAs, and no AWS access in `test.yml`.

## `experiment.yml`: one Experiment from GitHub

Manual (`workflow_dispatch`) only, with inputs `component` and optional `variant`
(the same as `make experiment`). It runs in the `experiments` environment, assumes
`recoverable-experiment`, runs the Experiment, runs the ledger guard, then commits
`evidence/ledger` and `runbooks` and pushes to `main` with rebase-and-retry. It
shares the `repo-writer` concurrency group with every other writer of generated
files (AD-13) and never cancels a run in progress. A run that fails after writing
a record still pushes the record, then fails the job. `tests/test_experiment_workflow.py`
pins the trigger, the environment, the group and the guard-before-push order.
Setup is in `ci-secrets-checklist.md`. `pages.yml` (below) rebuilds the
report after a push to `main`.

## `sli.yml`: the daily SLI file

Runs daily at 00:17 UTC (`schedule`) and by hand (`workflow_dispatch`) with an optional `day`
(`YYYY-MM-DD`, default yesterday in UTC; a malformed day, or today or a later day, fails before checkout (a partial day would be frozen by the write-once rule)). It
harvests that day with `recoverable slo harvest` and the run's own `github.token`
(`actions: read`, `contents: write` on the job; `permissions: {}` on top), runs the ledger guard,
commits only `slo/sli` as "sli: harvest DAY" and pushes to `main` with rebase-and-retry (the
guard runs before every attempt, up to 5). It shares the `repo-writer` group and never cancels a
run in progress. Its `pages` job calls `pages.yml` after the push, and only when one happened
(a push made with `GITHUB_TOKEN` starts no workflow, AD-13).

- **A run does nothing if the day's file is already on `main`:** no harvest, no commit, no Pages
  call, exit 0. A day is written once and never merged into. A real harvest failure (API 403, a
  bad graph) still fails the run.
- **No AWS role and no secret.** It needs a `main` that lets `github-actions[bot]` push
  (`ci-secrets-checklist.md`).
- Scheduled workflows run only from the default branch, and GitHub disables them after 60 days
  without repository activity; re-enable one under Actions if that happens.

`tests/test_sli_workflow.py` pins the triggers, the permissions, the group, the guard-before-push
loop and the Pages call, runs `actionlint` when installed, and dry-runs the steps against a local
bare origin and recorded API responses (first run, repeat run, a lost race, a rebase conflict).

## `pages.yml`: the published site

Runs on every push to `main`, on manual dispatch and when called (`workflow_call`). The
`build` job checks out the tip of `main`, installs Node 24 and uv, runs
`./scripts/build-pages.sh` (`npm ci`, then the build) and uploads `site/`; the `deploy` job, in
the `github-pages` environment, publishes it. The dashboard is at
https://dillon-based.github.io/recoverable/ and the Jinja report at `/report/`.

- **Called by `experiment.yml` and `sli.yml`:** a push made with `GITHUB_TOKEN` starts no workflow, so
  each one's `pages` job calls this one after its push (when the push happened; for the
  Experiment workflow whatever the Experiment's exit code), with `contents: read`, `pages: write` and
  `id-token: write` (AD-13). The build checks out `main`, not the calling commit, so it
  includes that push.

- **as_of is the HEAD commit time** (UTC, from `git show`), so one commit gives one page
  (AD-5). Run `./scripts/build-pages.sh` locally to write the same `site/` the workflow
  publishes; `--out DIR` changes the directory and other arguments go to `recoverable report`.
- **Permissions:** `contents: read`, `pages: write` and `id-token: write` (the last is what
  `deploy-pages` uses to prove the deployment). No AWS role, no secret, no
  `configure-aws-credentials`. Actions are pinned to commit SHAs, and checkout runs with
  `persist-credentials: false`.
- **Concurrency:** group `pages`, never cancelling a deployment in progress.
- **Repository setting (once, by the owner):** Settings > Pages > Build and deployment >
  Source: **GitHub Actions**. Until it is set, the first run's `configure-pages` step
  fails with a Pages-not-enabled error; set it and re-run the workflow.
- `site/` is never committed (AD-10); the Pages artifact is the only copy.

`tests/test_pages_workflow.py` pins the triggers, the permissions, the SHA pins, the absence
of AWS access and that the build command is deterministic.

## Running it locally

```bash
make ci-local      # same commands, same order; the graph-database tests run if Docker is up, gitleaks if installed (brew install gitleaks)
```

## Coming later

- **`conftest verify` (P2-012)** becomes a step of this workflow when `policies/` exists.
- **More workflows that reach AWS** (the Resilience Check) use the bootstrap OIDC roles and are separate files. `test.yml` never assumes a role. The Pages and SLI workflows have no AWS role.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ShallowHistoryError` | Keep `fetch-depth: 0` on the checkout |
| History guard fails on a PR branch | Rewrite the branch so no commit changes an existing ledger or SLI file; a revert commit does not clear it |
| `Schema drift` step fails | Run `uv run recoverable schemas` and commit `schemas/` |
| `uv sync --locked` fails | `uv.lock` is stale: run `uv lock` and commit it |
| Reconcile fails | A test errored during collection, or a selector changed; compare the two counts it prints |
| gitleaks flags a fixture | Scrub it (`000000000000` for account ids); never allowlist a real value |

## Badge

```markdown
![test](https://github.com/<owner>/recoverable/actions/workflows/test.yml/badge.svg)
```
