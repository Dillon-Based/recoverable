"""The recompute oracle and the byte-identical Forecast (story 14.3, test design R-008): P0."""

from __future__ import annotations

import ast
import json

import jsonschema
import pytest

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.model.forecast import Forecast
from tests.conftest import FIXED_AS_OF
from tests.support import forecast_oracle
from tests.support.forecast import (
    CATALOG,
    COST_MODEL_DOC,
    MIXED,
    MIXED_HEAD,
    MIXED_RECORDS,
    ROOT,
    TOLERANCES,
    forecast,
    forecast_input,
)

pytestmark = pytest.mark.p0


def _mixed(records=MIXED_RECORDS, tolerances=TOLERANCES) -> Forecast:
    return forecast(*MIXED, records=records, head=MIXED_HEAD, tolerances=tolerances)


@pytest.mark.covers("14.3:AC-1")
def test_the_oracle_recomputes_every_duration_from_its_named_sources():
    result = _mixed()
    policy_input = forecast_input(*MIXED, records=MIXED_RECORDS, head=MIXED_HEAD)
    labels = {e.contained.source.label for e in result.durations}
    assert labels == {"measured", "lower bound (aborted)", "unmeasured"}

    by_id = {record.record_id: record for record in MIXED_RECORDS}
    radius = {c["component"]: c["blast_radius"] for c in policy_input["changed_components"]}
    statuses = {(s["business_service"], s["component"]): s["status"] for s in policy_input["dependency_statuses"]}
    as_json = json.loads(canonical_json_bytes(result.model_dump(mode="json")))
    assert [(e["business_service"], e["component"]) for e in as_json["durations"]] == sorted(statuses)
    for entry in as_json["durations"]:
        pair = (entry["business_service"], entry["component"])
        fallback = [CATALOG.services[s].impact_tolerance.seconds for s in radius[pair[1]]]
        assert forecast_oracle.figures(entry) == forecast_oracle.recompute(entry, by_id, COST_MODEL_DOC, fallback)
        label, anchor = forecast_oracle.expected_label(statuses, MIXED_RECORDS, pair, FIXED_AS_OF)
        assert (entry["contained"]["source"]["label"], entry["contained"]["source"]["record_id"]) == (label, anchor)
        assert entry["bad"]["source"]["record_id"] == forecast_oracle.expected_anchor(
            MIXED_RECORDS, pair[1], FIXED_AS_OF
        )


@pytest.mark.covers("14.4:verify")
def test_the_oracle_recomputes_every_breach_from_its_duration_and_the_base_tolerance():
    tolerances = {"make-a-payment": 50.0}  # view-balance has none in the base
    result = _mixed(tolerances=tolerances)
    by_id = {record.record_id: record for record in MIXED_RECORDS}
    as_json = json.loads(canonical_json_bytes(result.model_dump(mode="json")))
    assert [(e["business_service"], e["component"]) for e in as_json["durations"]] == [
        ("make-a-payment", "card-network"),
        ("make-a-payment", "config-svc"),
        ("make-a-payment", "postgres"),
        ("make-a-payment", "redis"),
        ("view-balance", "config-svc"),
        ("view-balance", "postgres"),
    ]
    for entry in as_json["durations"]:
        tolerance = tolerances.get(entry["business_service"])
        assert entry["impact_tolerance_s"] == tolerance
        if tolerance is None:
            assert entry["beyond_tolerance"] is None
            continue
        durations = forecast_oracle.recompute(entry, by_id, COST_MODEL_DOC, [tolerance])
        assert forecast_oracle.breach_figures(entry) == forecast_oracle.breach(durations, tolerance)


@pytest.mark.covers("14.3:verify")
def test_the_oracle_imports_nothing_from_core_forecast():
    tree = ast.parse((ROOT / "tests/support/forecast_oracle.py").read_text(encoding="utf-8"))
    imported = [
        name
        for node in ast.walk(tree)
        for name in (  # every `import a.b` and `from a.b import c`
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else []
        )
    ]
    assert imported and not [name for name in imported if name.startswith("recoverable.core.forecast")], imported
    assert "recoverable.core" not in imported


@pytest.mark.covers("14.3:AC-2", "14.4:AC-3")
def test_two_runs_and_shuffled_records_give_byte_identical_canonical_json_that_fits_the_schema():
    shuffled = MIXED_RECORDS[4:] + MIXED_RECORDS[:4][::-1]  # a fixed reorder, so the anchor ties cannot hide
    assert shuffled != MIXED_RECORDS and sorted(shuffled, key=id) == sorted(MIXED_RECORDS, key=id)
    first, second, third = _mixed(), _mixed(), _mixed(tuple(shuffled))
    raw = canonical_json_bytes(first.model_dump(mode="json"))
    assert (
        raw
        == canonical_json_bytes(second.model_dump(mode="json"))
        == canonical_json_bytes(third.model_dump(mode="json"))
    )
    schema = json.loads((ROOT / "schemas/forecast.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(json.loads(raw), schema)
    assert Forecast.model_validate_json(raw) == first
