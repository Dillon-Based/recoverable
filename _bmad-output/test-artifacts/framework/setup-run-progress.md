---
run_id: 'setup-20261207-9b77ac6f'
recovery_decision: 'fresh'
workflowStatus: 'completed'
setup_scope: 'both'
setup_operation: 'create'
setup_entry: 'bmad-tea-framework'
ci_scope_answered: true
ci_scope_defaulted: false
framework_first_accepted: false
framework_reused: false
ci_platform: 'github-actions'
pipeline_action: 'create'
pipeline_target: '.github/workflows/test.yml'
active_phase: 'canonical-completion'
setup_parallel_started: false
parallel_workers: {}
phase_status:
  framework: 'completed'
  ci: 'completed'
phase_position:
  framework: 'phase-handoff'
  ci: 'canonical-completion'
phase_targets:
  framework: ['pyproject.toml', 'tests/', 'Makefile', '.claude/hooks/tea-enforce.cjs', '.tea/enforce-config.json', '.claude/settings.json']
  ci: ['.github/workflows/test.yml', 'scripts/ci-local.sh', 'docs/ci.md', 'docs/ci-secrets-checklist.md']
validation_reports: {}
edit_requests: {}
edit_applied: {}
phase_checkpoints:
  framework: '{test_artifacts}/framework/framework-setup-progress.md'
  ci: '{test_artifacts}/ci/ci-pipeline-progress.md'
contract:
  stack: 'backend'
  language: 'python'
  frameworks: ['pytest']
  toolchain: 'Python 3.12 (.python-version), uv'
  package_manager: 'uv'
  lockfile: 'uv.lock'
  install_commands: ['uv sync --locked']
  config_paths: ['pyproject.toml']
  test_dir: 'tests'
  test_commands:
    - 'uv run pytest'
    - 'uv run pytest -m "p0 and not live" -x'
    - 'uv run lint-imports'
  ci_test_commands:
    - 'uv run pytest -m "p0 and not live" -x --junitxml=test-results/junit-p0.xml'
    - 'uv run pytest -m "not live" -n auto --cov --cov-report=xml:test-results/coverage.xml --junitxml=test-results/junit.xml'
    - 'uv run lint-imports'
    - 'gitleaks (gitleaks/gitleaks-action, full history)'
  live_test_commands: ['RECOVERABLE_LIVE=1 uv run pytest -m live (operator only, never in CI)']
  service_commands: []
  artifact_paths: ['test-results/']
  ci_platform: 'github-actions'
  pipeline_action: 'create'
  pipeline_target: '.github/workflows/test.yml'
  test_surfaces: ['unit', 'integration']
  deferred_surfaces: ['dashboard Vitest + Playwright smoke (epic-dashboard, user decision 2026-12-07)']
  dependency_decisions:
    playwright_utils: 'inert (no package.json; Python backend)'
    pactjs_utils: 'inert (no Node runtime; relevance gate closed)'
  integration_flags:
    tea_use_playwright_utils: false
    tea_use_pactjs_utils: false
  pact_relevant: false
activation_completed: ['framework', 'ci']
hooks_started: []
hooks_completed: []
hook_instructions: {}
completion_hooks:
  ci.on_complete: 'skipped (empty)'
  framework.on_complete: 'skipped (empty)'
lastSaved: '2026-12-07T17:56:02Z'
---

# Shared Setup Progress

Both-scope Create run for Recoverable, executed sequentially (no parallel workers). Activation resolved empty canonical and CI hook lists, so no custom hooks ran. The worktree `/Users/dillonheffernan/Code/recoverable/.claude/worktrees/tea-system-test-design` stands in for `{project-root}`, so `{test_artifacts}` resolves to its `_bmad-output/test-artifacts`.

Run completed: framework and CI phases generated sequentially, validated (`make ci-local`, actionlint, shellcheck, hook exercise), completion hooks empty.
