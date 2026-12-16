# Test targets first, then the operator's estate targets.
.PHONY: install test test-p0 test-live lint-imports lint format typecheck ci-local policy-test

# Conftest runs the Policies; CI installs this release (docs/operator-guide.md, "Prerequisites").
CONFTEST_VERSION := 0.71.1

install:
	uv sync --locked

test:
	uv run pytest -n auto

test-p0:
	uv run pytest -m "p0 and not live" -x

# Operator only, after `make demo`: needs the deployed estate and AWS credentials.
# Records each live test's outcome per criterion it covers, for the traceability trace.
# Planning files live only in the main checkout, so a worktree writes there too.
LIVE_RESULTS ?= $(shell dirname "$$(git rev-parse --path-format=absolute --git-common-dir)")/_bmad-output/test-artifacts/live-verification-results.json

# Keep the option and path together so pytest does not treat an existing file as a test path.
test-live:
	RECOVERABLE_LIVE=1 uv run pytest -m live --live-results="$(LIVE_RESULTS)"

lint-imports:
	uv run lint-imports

# ruff: formatting and the lint rules in pyproject.toml. `make format` applies the safe fixes.
lint:
	uv run ruff format --check .
	uv run ruff check .

format:
	uv run ruff check --fix .
	uv run ruff format .

# ty over src/, scripts/ and sample-app/ (pyproject.toml); warnings fail too.
typecheck:
	uv run ty check

policy-test:
	conftest verify --policy policies

# Same steps as the PR workflow (.github/workflows/test.yml), minus gitleaks.
ci-local:
	./scripts/ci-local.sh

.PHONY: demo demo-up demo-down teardown-check

# Operator only: the whole loop (up, probe, discover, runbooks, one Experiment per target
# Component, report, then checks). Leaves the estate up; commits and pushes nothing.
demo:
	RECOVERABLE_LIVE_RESULTS="$(LIVE_RESULTS)" ./scripts/demo.sh demo

demo-up:
	./scripts/demo.sh up

demo-down:
	RECOVERABLE_LIVE_RESULTS="$(LIVE_RESULTS)" ./scripts/demo.sh down

# Operator only, after the pushed commit's workflows ran: reads GitHub and AWS, changes neither, and
# records what they show for the traceability trace (docs/operator-guide.md, "Live evidence").
.PHONY: evidence-github
evidence-github:
	uv run python -m scripts.evidence_github --live-results="$(LIVE_RESULTS)"

# Read-only; `demo-down` already ends with it.
teardown-check:
	uv run python scripts/teardown_check.py

.PHONY: discover

# Operator only, on a deployed estate with recent Probe traffic. Never commits or pushes.
discover:
	./scripts/discover.sh

.PHONY: fixtures

# Operator only: needs the deployed estate and AWS credentials; reads shared state only.
fixtures:
	./scripts/plan-fixture.sh

.PHONY: experiment

# Operator only, on a deployed estate with AWS credentials. Never commits or pushes.
experiment:
	./scripts/experiment.sh

.PHONY: graphdb-up graphdb-down test-graphdb

# Local Neo4j Community in Docker (no AWS, no cost) for the graph-database queries.
graphdb-up:
	docker compose -f graphdb/compose.yaml up -d --wait

graphdb-down:
	docker compose -f graphdb/compose.yaml down -v

# Fails (pytest exit 5) when no test is selected; the tests fail when the database is absent.
# No xdist: every test clears and reloads the one shared database, so parallel workers would interleave.
test-graphdb:
	uv run pytest -m graphdb -p no:xdist

.PHONY: dashboard dashboard-preview dashboard-smoke

# Builds the whole published site into site/: the dashboard at the root, the report at site/report/
# (scripts/build-pages.sh, as_of the HEAD commit time).
dashboard:
	./scripts/build-pages.sh

# Serves the built site/ at http://localhost:4173 (run `make dashboard` first).
dashboard-preview:
	cd dashboard && npm run preview

# The Playwright smoke test (P2-016) against vite preview of site/: every request is a static file
# from the page's own origin. Needs a browser once: `cd dashboard && npx playwright install chromium`.
dashboard-smoke: dashboard
	cd dashboard && npm run smoke
