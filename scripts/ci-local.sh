#!/usr/bin/env bash
# Run the PR workflow's steps locally, in the same order and with the same
# commands as .github/workflows/test.yml. gitleaks runs only if installed.
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p test-results

echo "==> install"
uv sync --locked

echo "==> service catalog validation"
uv run recoverable validate

echo "==> lint-imports (AD-1)"
uv run lint-imports

echo "==> schema drift"
uv run recoverable schemas --check

echo "==> P0, fail fast"
uv run pytest -m "p0 and not live and not graphdb" -x --junitxml=test-results/junit-p0.xml

echo "==> all non-live tests, parallel, with coverage"
uv run pytest -m "not live and not graphdb" -n auto \
  --cov --cov-report=xml:test-results/coverage.xml --cov-report=term \
  --junitxml=test-results/junit.xml

echo "==> reconcile executed vs discovered"
uv run python scripts/reconcile_test_counts.py test-results/junit.xml "not live and not graphdb"

if command -v gitleaks >/dev/null 2>&1; then
  echo "==> gitleaks"
  gitleaks git --redact --no-banner .
else
  echo "==> gitleaks not installed; skipped locally (CI always runs it)"
fi

echo "==> ci-local passed"
