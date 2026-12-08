# Test targets. Stage targets (`demo`, `demo-up`, ...) arrive with
# epic-sample-estate and call `recoverable <stage>`.
.PHONY: install test test-p0 test-live lint-imports ci-local

install:
	uv sync --locked

test:
	uv run pytest -n auto

test-p0:
	uv run pytest -m "p0 and not live" -x

# Operator only, after `make demo`: needs the deployed estate and AWS credentials.
test-live:
	RECOVERABLE_LIVE=1 uv run pytest -m live

lint-imports:
	uv run lint-imports

# Same steps as the PR workflow (.github/workflows/test.yml), minus gitleaks.
ci-local:
	./scripts/ci-local.sh

.PHONY: demo-up demo-down teardown-check

demo-up:
	./scripts/demo.sh up

demo-down:
	./scripts/demo.sh down

# Read-only; `demo-down` already ends with it.
teardown-check:
	uv run python scripts/teardown_check.py

.PHONY: fixtures

# Operator only: needs AWS credentials, not a deployed estate. Never touches the shared state.
fixtures:
	./scripts/plan-fixture.sh
