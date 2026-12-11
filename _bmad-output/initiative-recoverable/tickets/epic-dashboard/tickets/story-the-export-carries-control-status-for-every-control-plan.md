---
title: 'The export carries Control Status for every Control'
type: 'feature'
ticket: '3'
created: '2026-12-11'
status: built
route: 'oneshot'
route_source: 'auto'
risk: 'medium'
review: 'none'
warnings: []
deferred: []
---

## Intent

`core.export.build` takes the Control Map (read by the CLI from `controls/`, not by core) and adds additive `controls[]` to `site-data.json`: framework, id, Control Status, evidencing record ids and latest record time, all from `core.evidence.control_statuses` with the injected `as_of`. Schema and types regenerated.

## Verification

- `uv run pytest -n auto -m "not live and not graphdb"` — 1162 passed
- `uv run recoverable schemas --check` — match; `uv run lint-imports` — 8 kept
- `cd dashboard && npm run types:check && npm run typecheck && npm test` — pass

## Auto Run Result

Status: built

Summary: `ControlView` added to the site-data model; `build(..., control_map=)` maps `control_statuses` rows to it; `recoverable report` gained `--controls` (default `controls`). Tests: 30-day ledger Evidenced, 120-day Lapsed, no-record Control No Evidence, and exported values equal `core.evidence.control_statuses` (P2-015, P1-007). Dashboard fixtures gained `controls`.

Review: none (oneshot, additive). ruff is not installed here, so lint was not run.
