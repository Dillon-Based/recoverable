# Fixture ledgers

Fixture Evidence Ledgers for tests that run without AWS. Every date is
set against the fixed `as_of` 2026-12-07T12:00:00Z (`FIXED_AS_OF` in
`tests/conftest.py`, the `as_of` fixture).

Each folder is its own ledger root. `record_id` and `run_id` are unique across
all of them, so cases can also be merged into one ledger.

| Case | Records | `recorded_at` | Holds |
| --- | --- | --- | --- |
| `records-30-days-old` | one Discovery Record, one Experiment Record | 2026-11-07T12:00:00Z | both Results passed |
| `records-120-days-old` | one Discovery Record, one Experiment Record | 2026-08-09T12:00:00Z | both Results passed |
| `framework-without-records` | one Discovery Record | 2026-11-07T12:00:00Z | no record for DORA |
| `one-forecast` | one Change Forecast Record | 2026-12-06T12:00:00Z | priced postgres change, anchored on the Experiment in `records-30-days-old`, with synthetic Git ids |
| `one-failed-result` | one Experiment Record | 2026-12-06T12:00:00Z | `make-a-payment` Failed Result, `view-balance` passed |
| `two-failed-results` | one Experiment Record | 2026-12-06T12:00:00Z | two Failed Results |
| `full-coverage-one-failed` | six Experiment Records, one per Component of `tests/fixtures/discovery/graph.json` | 2026-12-06T12:00:00Z | a Result for each of its 9 Dependencies; `make-a-payment`/`card-network` Failed, the rest passed |
| `one-aborted-result` | one Experiment Record, aborted at the 360 s deadline | 2026-12-06T12:00:00Z | `make-a-payment` aborted Result (not passed, Disruption Duration 359 s), `view-balance` passed |

Every Experiment targets `postgres`, except those of `full-coverage-one-failed`, which target their own Component. Results carry an Impact Tolerance of
180.0 s and agree with their 1 s Probe timelines, which cover the same seconds
for both Business Services.

A Discovery Record's `graph_sha256` is that of `tests/fixtures/graph/graph.json`,
but its `body.as_of` is 30 minutes before its `recorded_at`, not that file's
`as_of`. Rebuilding the record from the file gives a different `body.as_of`.

Load one case:

```python
from recoverable.adapters.ledger_store import load_records

records = load_records(repo_root / "tests/fixtures/ledgers/one-failed-result")
```

The files are canonical JSON and are hand-written except for the priced forecast built with `core.evidence`. Their
`controls` and `control_map_version` are what the Control Map stamped when they
were written; like ledger records, they do not follow later changes to it.
