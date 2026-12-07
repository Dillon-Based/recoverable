---
run_id: 'setup-20261207-9b77ac6f'
setup_scope: 'both'
setup_operation: 'create'
workflowStatus: 'completed'
stepsCompleted: ['step-01-preflight', 'step-02-generate-pipeline', 'step-03-configure-quality-gates', 'step-04-validate-and-summary']
lastStep: 'step-04-validate-and-summary'
lastSaved: '2026-12-07'
hooks_started: []
hooks_completed: []
contract_ref: '{test_artifacts}/framework/setup-run-progress.md#contract'
---

# CI Pipeline Setup Progress: Recoverable

**Platform:** GitHub Actions, `.github/workflows/test.yml` (create)
**Stack:** backend, pytest via uv
**Execution mode:** sequential

## Step 1: Preflight

- Git worktree present (marker file). **No remote configured**, so the platform comes from the architecture (GitHub Actions, AD-9/AD-12) and the default, and the first CI run waits on a push.
- Stack/framework taken from the frozen contract (new framework in this run); no drift between the contract and the files on disk.
- Local tests pass: `uv run pytest -n auto`, 18 passed; P0 4 passed; `lint-imports` 2 kept.
- Platform: `ci_platform = auto`, with no existing CI config and no remote, so `github-actions` by default; action `create`, target `.github/workflows/test.yml`.
- Environment: Python 3.12 from `.python-version`; uv cache keyed on `uv.lock`.
- TEA flags: Playwright Utils and Pact.js Utils are both inert (no `package.json`, no contract tests), so no burn-in utility and no contract jobs.

## Step 2: Generate Pipeline

Three parallel jobs: `import contract (AD-1)`, `pytest (non-live)` (P0 `-x`, then `-n auto` with coverage and JUnit, then count reconciliation, then artifact upload), and `secret scan (AD-15)` (gitleaks-action, full history). Triggers are `pull_request`, push to `main`, and `workflow_dispatch`. Concurrency cancels superseded runs. Token is `contents: read`. Every action is pinned to a commit SHA resolved from the release tags with `git ls-remote` (checkout v7.0.1, setup-uv v10.4.2, upload-artifact v7.0.2, gitleaks-action v3.0.0). A comment placeholder marks where the Tier 2 dashboard job goes.

Helper scripts: `scripts/ci-local.sh` (same commands, same order) and `scripts/reconcile_test_counts.py`. `scripts/test-changed.sh` was skipped because the test design runs every non-live test on every PR.

## Step 3: Quality Gates

- P0 = 100% (fail fast). Any other failure also fails the job. A P1 failure accepted in writing becomes `xfail(strict=True)` with its triage reason.
- Executed count must equal discovered count, and must be non-zero.
- Burn-in skipped: backend only, with no browser or device surface (documented).
- No retries, because the core is deterministic (AD-1) and a retry would hide nondeterminism.
- No sharding matrix: the suite runs in about 1 s and xdist parallelises inside one job.
- Notifications: GitHub's default failed-run notifications.
- Core coverage ≥ 80% is documented as proposed and not enforced.
- No `ci/evaluation-ci-plan.json` exists, so step 3b had nothing to render.

## Step 4: Validate & Summary

- `actionlint .github/workflows/test.yml`: clean. `shellcheck scripts/ci-local.sh`: clean.
- Injection: no `github.event.*` or `inputs.*` in any `run:` block; there is nothing to route through `env:`.
- Contract consistency: the workflow's install and test commands, lockfile, test dir and artifact paths match the frozen contract and `scripts/ci-local.sh` byte for byte.
- Executed `make ci-local`: lint-imports 2 kept; P0 4 passed; non-live 18 passed; reconcile 18/18. gitleaks is not installed locally (CI runs it).
- Negative checks: reconcile exits 1 on 4-vs-18; a `live` test is skipped even under a mistaken `-m p1`; import contract breaks on planted `subprocess`, `boto3` and `recoverable.adapters` imports.
- Docs: `docs/ci.md`, `docs/ci-secrets-checklist.md`. No secrets are required.
- **Not validated:** the first real Actions run. There is no remote yet, so pushing is the next step.
