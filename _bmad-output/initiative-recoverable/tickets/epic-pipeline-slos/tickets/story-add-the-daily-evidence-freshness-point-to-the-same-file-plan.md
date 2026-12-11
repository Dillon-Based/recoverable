---
title: 'Add the daily evidence freshness point to the same file'
type: 'feature'
ticket: '3'
created: '2026-12-11'
status: built
baseline_revision: '8b9055255307cdadf3c24bc1f0bccb7fc80d0df4'
route: 'oneshot'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: [quick]
review_loop_iteration: 0
followup_review_recommended: false
context: []
warnings: []
deferred: []
---

<intent-contract>

## Intent

**Problem:** The day's SLI file holds only check latency and success; the third Pipeline SLO, evidence freshness, has no point, and a day with no check runs writes an empty file.

**Approach:** `slo harvest` also computes one `evidence-freshness` point per day: `core.status.dependency_statuses` over the committed graph and ledger with the day's end (23:59:59.999999 UTC) as the injected `as_of`; good when no Critical Dependency is Stale. A pure `core.slo.freshness_point` maps the `StatusReport` to the point and never recomputes Stale. It is written in the same create-only file.

## Boundaries & Constraints

Inputs: `--graph` (default `state/graph.json`), `--catalog` (validated), `--ledger` (default `evidence/ledger`; missing means all Untested, which is not Stale). Point: `run_id` null, `value` = number of Stale Critical Dependencies, `as_of` = day's end, `seeded` false. A day with no runs still has exactly one point. No change to the workflow, ledger records or `core.status`.

</intent-contract>

## Implementation Notes

Oneshot: about 40 lines of code plus tests. Files: `core/slo.py` (`day_end`, `freshness_point`), `cli/slo.py` and `cli/main.py` (inputs, wiring), `tests/slo/test_freshness.py`, `tests/cli/test_slo_harvest_cli.py`, README line.

## Plan Change Log

## Review Triage Log

### 2026-12-11 — Review pass
- verdicts: 4 findings — high 0, medium 0, low 0, false 4, maybe-false 0
- findings:
  - `[false]` `reject` tests use 89.5/91.5 days, not 89/91 — both sit either side of the 90-day line the ticket checks; the 90-day boundary belongs to core.status.
  - `[false]` `reject` private `_load_graph` import — follows the existing `_fail` pattern in the same module.
  - `[false]` `reject` CLI tests depend on committed state/graph.json and ledger — they assert no `good` value on that path and fail loudly, not silently.
  - `[false]` `reject` catalog validated, result discarded — the ticket asks for validation only.

## Verification

**Commands:**
- `uv run pytest tests/slo tests/cli/test_slo_harvest_cli.py` -- expected: pass
- `uv run lint-imports` -- expected: contracts kept
- `uv run pytest -n auto` -- expected: whole suite passes

## Auto Run Result

Status: built. Summary: `recoverable slo harvest` now also writes one `evidence-freshness` point per day into the same create-only file: `core.status.dependency_statuses` over `--graph` and `--ledger` (catalog validated) with the day's end (23:59:59.999999 UTC) as the injected `as_of`; `core.slo.freshness_point` only counts Stale. A day with no runs has exactly one point.
Files changed: `src/recoverable/core/slo.py` (day_end, freshness_point), `src/recoverable/cli/slo.py`, `src/recoverable/cli/main.py` (inputs, wiring), `tests/slo/test_freshness.py`, `tests/cli/test_slo_harvest_cli.py`, `README.md`.
Review: patches applied 0; deferred 0; rejected 4 (see Review Triage Log). Follow-up review recommended: false.
Verification: full suite 1209 passed, 2 skipped (need Postgres/Moto); lint-imports 8 kept.
Residual risks: the harvest now fails if the committed graph, catalog or ledger is unusable.
