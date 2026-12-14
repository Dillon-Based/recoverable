#!/usr/bin/env bash
# Run the PR workflow's steps locally, in the same order and with the same
# commands as .github/workflows/test.yml. The graph-database job runs only when
# the Docker daemon is reachable (it starts Neo4j with make graphdb-up); gitleaks
# runs only if installed.
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p test-results

echo "==> install"
uv sync --locked

echo "==> service catalog validation"
uv run recoverable validate

echo "==> lint-imports (AD-1)"
uv run lint-imports

echo "==> ruff format and lint"
uv run ruff format --check .
uv run ruff check .

echo "==> ty"
uv run ty check

echo "==> policy tests (Conftest 0.71.1)"
conftest verify --policy policies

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

if docker info >/dev/null 2>&1; then
  echo "==> graph-database equivalence (Neo4j)"
  make graphdb-up
  PYTEST_ADDOPTS=--junitxml=test-results/junit-graphdb.xml make test-graphdb
  uv run python scripts/reconcile_test_counts.py test-results/junit-graphdb.xml graphdb
else
  echo "==> Docker not running; graph-database tests skipped locally (CI always runs them)"
fi

if command -v gitleaks >/dev/null 2>&1; then
  echo "==> gitleaks"
  gitleaks git --redact --no-banner .
else
  echo "==> gitleaks not installed; skipped locally (CI always runs it)"
fi

echo "==> ci-local passed"
