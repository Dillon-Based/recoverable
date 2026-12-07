---
run_id: 'setup-20261207-9b77ac6f'
setup_scope: 'both'
setup_operation: 'create'
workflowStatus: 'completed'
stepsCompleted: ['step-01-preflight', 'step-02-select-framework', 'step-03-scaffold-framework', 'step-04-docs-and-scripts', 'step-05-validate-and-summary']
lastStep: 'step-05-validate-and-summary'
lastSaved: '2026-12-07'
hooks_started: []
hooks_completed: []
contract_ref: '{test_artifacts}/framework/setup-run-progress.md#contract'
---

# Framework Setup Progress: Recoverable

**Stack:** backend (Python 3.12, uv, src layout)
**Framework:** pytest 9.2 + pytest-xdist + pytest-cov + import-linter
**Execution mode:** sequential
**Date:** 2026-12-07

---

## Step 1: Preflight Checks

### Stack Detection

`config.test_stack_type` was `auto`. The repo is greenfield: no manifest of any kind (`pyproject.toml`, `package.json`, etc.), no mobile indicators. The stack therefore comes from `architecture-recoverable.md` § Stack and § Structural Seed: Python 3.12 + uv (`uv.lock` committed), pytest 9.2, import-linter 2.17, `src/recoverable/{core,adapters,cli}`. The TypeScript dashboard (`dashboard/`, Vite 8) is Tier 2 with no code yet. Detected stack: `backend`.

### Prerequisites

- Backend manifest: **absent.** Preflight would normally halt here. The user confirmed scaffolding from the architecture on a codeless repo (2026-12-07), so the scaffold creates a minimal `pyproject.toml` that matches the architecture's stack table. epic-sample-estate entry 1 extends it with runtime dependencies.
- No existing test framework: confirmed (no `conftest.py`, `pytest.ini`, `tests/`).
- Write permissions: confirmed (isolated worktree `worktree-tea-system-test-design`).

### Project Context

- Functional core / imperative shell (AD-1): `recoverable.core` is pure and imports only stdlib, networkx, pydantic, jinja2; an import-linter contract in CI enforces it.
- Test design (`_bmad-output/test-artifacts/test-design/`) fixes markers `p0`–`p3` + `live`, `tests/builders.py`, `tests/fakes/`, module-mirroring test folders, and the PR order "P0 fail-fast, then `-n auto`".
- No auth or HTTP API surface in the product; live verifications run only after `make demo` with operator credentials.

## Step 2: Framework Selection

### Decision

pytest (backend, Python). `config.test_framework` was `auto`; the architecture pins pytest 9.2.

### Rationale

Python is the only implementation language for the core and adapters; pytest is the default, the architecture names it, and the test design's examples already use pytest markers, parametrize and `tmp_path`. pytest-xdist delivers the `-n auto` parallelism the QA execution strategy assumes; pytest-cov produces the `coverage.xml` the NFR table names as evidence; import-linter is the AD-1 contract.

### Contract

Frozen in the run journal (`setup-run-progress.md`): `uv sync --locked`; local `uv run pytest` (addopts exclude `live`); CI P0 fail-fast then `-n auto` with coverage and JUnit to `test-results/`; `uv run lint-imports`; gitleaks; GitHub Actions at `.github/workflows/test.yml` (create). Playwright Utils and Pact.js Utils are inert: no `package.json`, no Node runtime, no consumer-provider boundary this repo owns.

## Step 3: Scaffold Framework

Execution mode: `sequential` (config `auto`; this run did not spawn workers).

- **Manifest:** `pyproject.toml` (uv_build, `requires-python >=3.12,<3.13`, dev group: pytest 9.2, pytest-xdist 3.8, pytest-cov 7.1, pytest-timeout 2.4, import-linter 2.x), `uv.lock`, `.python-version` (3.12).
- **Package skeleton:** `src/recoverable/{core,adapters,cli}/__init__.py`, docstrings only.
- **pytest config:** strict markers/config, importlib import mode, `pythonpath = ["."]`, default `-m "not live"`, `xfail_strict`, 60 s timeout, markers `p0`–`p3` + `live`.
- **import-linter:** forbidden contract (core must not import adapters, cli, boto3, botocore, httpx, ulid, subprocess) plus a layers contract cli > adapters > core. Verified that both break on planted imports, then reverted.
- **Coverage:** branch coverage over `recoverable`; the 80% core gate is documented, not enforced (proposed, not ratified).
- **Env:** `.env.example` (`TEST_ENV`, `RECOVERABLE_LIVE`, `BASE_URL`, `API_URL`, `AWS_REGION=us-east-1`, `AWS_PROFILE`), `.gitignore`.
- **Fixtures (`tests/conftest.py`):** `repo_root`, `as_of` (2026-12-07T12:00Z), `new_id` (deterministic ULID sequence), and a collection hook that skips `live` unless `RECOVERABLE_LIVE=1`.
- **Builders (`tests/builders.py`):** `probe`, `business_service`, `dependency`, `probe_timeline` with overrides and named domain literals. Faker is deliberately not used, because AD-1 requires determinism and isolation comes from `tmp_path`.
- **Support:** `tests/support/ids.py` (ULID encoder), `tests/support/repo_guards.py` (ledger history guard, fixture-leak scan). `tests/fakes/` and `tests/fixtures/` are placeholders for B-2 and B-1.
- **Sample tests:** `tests/test_repo_guards.py` holds 4 P0 tests (P0-002 append-only ledger and SLI history, against the real repo and a throwaway git repo) and 7 P1 tests (shallow-clone refusal; P1-024 fixture scrub). `tests/test_support.py` holds 7 P3 reference examples.
- **Pact:** skipped. The relevance gate is closed: no Node runtime, and no consumer-provider boundary that this repo owns.

## Step 4: Documentation & Scripts

- `tests/README.md`: setup, run commands, markers, layout, patterns, enforcement, CI, troubleshooting, knowledge refs.
- `Makefile`: `install`, `test`, `test-p0`, `test-live`, `lint-imports`, `ci-local`.
- Write-time hook: `.claude/hooks/tea-enforce.cjs` copied byte for byte (`cmp` clean, sha256 `6d3aad7a…82fc5`); `.tea/enforce-config.json` with pytest globs only; `--pre/--post/--stop` registered in new `.claude/settings.json`. Exercised: `time.sleep` blocked (H1), `assert 1 == 1` blocked (C3), real test files pass `--post`, `--stop` exits 0.

## Step 5: Validate & Summary

### Checklist Validation

- Preflight: stack detected (backend), framework conflict none: pass. The manifest was absent, which is an accepted deviation (created from the architecture, with user confirmation).
- Framework selection justified (pytest, pinned by architecture): pass.
- Directory structure: `tests/` with `conftest.py`, `support/`, `fakes/`, `fixtures/`, `builders.py`. Python equivalents replace the Playwright `support/fixtures/factories` folders: pass.
- Config: strict markers, P0–P3 + live markers, testpaths, coverage, timeout: pass. The Playwright timeout, trace and baseURL rows are N/A (no browser surface).
- Fixtures/factories: `repo_root`, `as_of`, `new_id`; builders with overrides. Faker is N/A by design (AD-1 determinism): pass.
- Docs/scripts: `tests/README.md`, `Makefile` targets: pass.
- Enforcement hook: byte-identical copy, sha pinned, pytest-only globs, three hooks registered; exercised (H1 and C3 block, real tests clean, `--stop` exit 0): pass.
- Execution: `uv run pytest -n auto` 18 passed; P0 4 passed; `lint-imports` 2 kept: pass.

### Completion Summary

- **Framework:** pytest 9.2 + xdist + cov + timeout + import-linter on Python 3.12/uv.
- **Next steps:** add runtime dependencies and `core.model` (epic-sample-estate entry 1); switch the builders to the models; land the B-1 fixtures under `tests/fixtures/` (the scrub test already guards them); add `fail_under` once core has code.
- **Knowledge fragments:** `fixture-architecture.md`, `data-factories.md`, `test-quality.md`.
