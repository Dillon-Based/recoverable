"""One ledger before and after adding a priced forecast, through every reader (AD-6)."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from recoverable.adapters.ledger_sql import query_ledger
from recoverable.adapters.ledger_store import load_records
from recoverable.cli.inputs import load_inputs
from recoverable.core import evidence, export, runbook, status
from recoverable.core.forecast import forecast
from recoverable.core.model.site_data import ControlView
from recoverable.core.policy_input import TierResult
from tests import builders
from tests.support.ledger_sql import (
    CONTROLS_NOT_EVIDENCED,
    COVERAGE,
    FIXTURES,
    GRAPH,
    LATEST_EXPERIMENT,
    RESULTS_AGAINST_TOLERANCE,
)

pytestmark = [pytest.mark.p1, pytest.mark.covers("15.1:verify")]
CONTROL = "nist-csf-2.0:ID.RA-07"


def _forecast(records, model, as_of):
    policy_input = {
        "planned_changes": [{"component": "postgres"}],
        "changed_components": [{"component": "postgres", "blast_radius": ["make-a-payment"]}],
        "dependency_statuses": [{"business_service": "make-a-payment", "component": "postgres", "status": "Passing"}],
    }
    return forecast(
        policy_input,
        TierResult("1.0.0", "high", ()),
        records=records,
        cost_model=model,
        as_of=as_of,
        base_tolerances={"make-a-payment": 180.0},
    )


@pytest.fixture
def ledgers(repo_root: Path, tmp_path: Path, as_of) -> SimpleNamespace:
    """The same ledger before and after one priced forecast is added, and what the readers need."""
    fixtures = repo_root / FIXTURES
    baseline = fixtures / "records-30-days-old"
    combined = shutil.copytree(baseline, tmp_path / "ledger")
    shutil.copytree(fixtures / "one-forecast", combined, dirs_exist_ok=True)
    before, after = load_records(baseline), load_records(combined)
    assert [r.kind for r in after] == ["discovery", "experiment", "forecast"]
    _, experiment, change = after
    assert change.controls == (CONTROL,)
    inputs = load_inputs(
        graph=repo_root / GRAPH,
        runbook_templates=repo_root / "templates/runbook",
        cost_model=repo_root / "cost-model.yaml",
    )
    return SimpleNamespace(
        baseline=baseline,
        combined=combined,
        before=before,
        after=after,
        experiment=experiment,
        change=change,
        inputs=inputs,
        catalog=builders.catalog(),
    )


def test_a_forecast_record_changes_no_dependency_status(ledgers, as_of):
    reports = [
        status.dependency_statuses(ledgers.inputs.graph, records, as_of=as_of)
        for records in (ledgers.before, ledgers.after)
    ]
    assert reports[0] == reports[1]
    assert reports[0].overall == reports[1].overall
    assert reports[0].overall.passing > 0


def test_a_forecast_record_changes_no_runbook(ledgers, as_of):
    inputs = ledgers.inputs
    books = [
        runbook.render(inputs.graph, ledgers.catalog, inputs.runbook_templates, as_of, records)
        for records in (ledgers.before, ledgers.after)
    ]
    assert books[0] and books[0] == books[1]


def test_a_forecast_record_is_never_the_anchor_of_a_forecast(ledgers, as_of):
    original = _forecast(ledgers.before, ledgers.inputs.cost_model, as_of)
    assert original.durations[0].contained.source.record_id == ledgers.experiment.record_id
    assert _forecast(ledgers.after, ledgers.inputs.cost_model, as_of) == original


def test_only_the_change_risk_control_gains_evidence(ledgers, repo_map, as_of):
    change = ledgers.change
    old, new = [
        evidence.control_statuses(records, control_map=repo_map, as_of=as_of)
        for records in (ledgers.before, ledgers.after)
    ]
    index = next(i for i, row in enumerate(old) if row.control == CONTROL)
    assert old[index] == evidence.ControlEvidence(CONTROL, evidence.ControlStatus.NO_EVIDENCE, (), None)
    updated = evidence.ControlEvidence(
        CONTROL, evidence.ControlStatus.EVIDENCED, (change.record_id,), change.recorded_at
    )
    assert new == (*old[:index], updated, *old[index + 1 :])


def test_the_site_export_gains_only_the_control_evidence_and_the_forecast_entry(ledgers, repo_map, as_of):
    change = ledgers.change
    site, published = [
        export.build(ledgers.inputs.graph, ledgers.catalog, records, as_of, control_map=repo_map)
        for records in (ledgers.before, ledgers.after)
    ]
    empty = ControlView(
        framework="nist-csf-2.0", id=CONTROL, status="No Evidence", record_ids=(), latest_recorded_at=None
    )
    index = next(i for i, row in enumerate(site.controls) if row.id == CONTROL)
    assert site.controls[index] == empty
    active = ControlView(
        framework="nist-csf-2.0",
        id=CONTROL,
        status="Evidenced",
        record_ids=(change.record_id,),
        latest_recorded_at=change.recorded_at,
    )
    expected = (*site.controls[:index], active, *site.controls[index + 1 :])
    [entry] = published.forecasts
    assert (entry.record_id, entry.tier) == (change.record_id, change.body.forecast.tier)
    assert [(p.business_service, p.component, p.measured) for p in entry.pairs] == [
        (p.business_service, p.component, ()) for p in change.body.forecast.durations
    ]
    assert site.forecasts == ()
    assert published == site.model_copy(update={"controls": expected, "forecasts": (entry,)})


def test_the_saved_queries_and_the_ledger_table_see_the_forecast(ledgers, repo_root, repo_map, as_of):
    change = ledgers.change
    controls = [row.control for row in evidence.control_statuses(ledgers.before, control_map=repo_map, as_of=as_of)]

    def query(root, sql):
        return query_ledger(root, sql, as_of=as_of, controls=controls, graph=repo_root / GRAPH)

    for name in (COVERAGE, LATEST_EXPERIMENT, RESULTS_AGAINST_TOLERANCE, CONTROLS_NOT_EVIDENCED):
        sql = (repo_root / "sql/queries" / f"{name}.sql").read_text(encoding="utf-8")
        columns, rows = query(ledgers.baseline, sql)
        assert rows
        if name == CONTROLS_NOT_EVIDENCED:
            rows.remove((CONTROL, "No Evidence", None))
        assert query(ledgers.combined, sql) == (columns, rows)

    _, [row] = query(
        ledgers.combined,
        """
        SELECT body.pr, body.base_commit, body.merge_commit, body.checked_head, body.as_of,
               body.labels, body.input_versions, body.forecast
        FROM ledger WHERE kind = 'forecast' AND recorded_at <= $as_of
    """,
    )
    body = change.body
    assert row[:-1] == (
        body.pr,
        body.base_commit,
        body.merge_commit,
        body.checked_head,
        body.as_of,
        list(body.labels),
        body.input_versions,
    )
    assert json.loads(row[-1]) == body.forecast.model_dump(mode="json")
