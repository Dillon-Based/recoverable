"""`core.forecast`: the Failure Scenario durations of each pair in a changed Component's Blast Radius (story 14.3)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.core.catalog import parse_catalog
from recoverable.core.forecast import forecast
from recoverable.core.model.forecast import NO_CUSTOMER_IMPACT, CostModel, Forecast
from recoverable.core.model.graph import Graph
from recoverable.core.model.record import ExperimentRecord
from recoverable.core.policy_input import TierResult
from recoverable.core.policy_input import build as build_policy_input
from tests.builders import component, dependency
from tests.conftest import FIXED_AS_OF

ROOT = Path(__file__).resolve().parents[2]
CATALOG = parse_catalog(yaml.safe_load((ROOT / "tests/fixtures/services-180.yaml").read_text(encoding="utf-8")))
FULL = tuple(load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"))
ABORTED = tuple(load_records(ROOT / "tests/fixtures/ledgers/one-aborted-result"))
POSTGRES_ID = "01M95KKAG0F1XT0RE00000000J"  # full-coverage-one-failed: postgres, 12 s, both Results 180 s
ABORTED_ID = "01M95KKAG0F1XT0RE00000000N"  # one-aborted-result: postgres, aborted at 359 s
TIER = TierResult("1.0.0", "high", ())
# Distinct values, so a figure taken from the wrong key cannot pass.
COST_MODEL_DOC: dict[str, Any] = {
    "version": 1,
    "statement": "invented for a synthetic estate",
    "durations": {
        "alerting_delay_s": {"low": 20, "high": 90, "label": "assumed"},
        "manual_rollback_s": {"low": 100, "high": 400, "label": "assumed"},
        "fix_forward_multiplier": {"low": 2, "high": 5, "label": "assumed"},
        "unmeasured_default_s": {"low": 45, "high": 700, "label": "unmeasured"},
    },
}
COST_MODEL = CostModel.model_validate(COST_MODEL_DOC)
TOLERANCES = {service_id: float(s.impact_tolerance.seconds) for service_id, s in CATALOG.services.items()}

pytestmark = pytest.mark.p1


def _graph(extra_dependents: tuple[str, ...] = (), *, config_svc: bool = False) -> Graph:
    data = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
    if config_svc or extra_dependents:
        data["components"].append(component("config-svc"))
    data["dependencies"] += [dependency(service, "config-svc") for service in extra_dependents]
    return Graph.model_validate_json(json.dumps(data))


BASE = _graph()


def _planned(*components: str) -> tuple[dict, dict]:
    """Base and head planned values in which each of `components` changes: an update, or a create for config-svc."""
    base, head = {}, {}
    for name in components:
        address = f"aws_ecs_service.{name.replace('-', '_')}"
        if name != "config-svc":
            base[address] = {"type": "aws_ecs_service", "component": name, "values": {"desired_count": 1}}
        head[address] = {"type": "aws_ecs_service", "component": name, "values": {"desired_count": 2}}
    return base, head


def _input(*components: str, records=FULL, head: Graph = BASE, as_of: datetime = FIXED_AS_OF) -> dict:
    base_planned, head_planned = _planned(*components)
    return build_policy_input(
        BASE, head, CATALOG, as_of, records, base_planned=base_planned, head_planned=head_planned, tier_data=None
    )


def _forecast(
    *components: str, records=FULL, head: Graph = BASE, cost_model=COST_MODEL, as_of=FIXED_AS_OF, tolerances=TOLERANCES
):
    policy_input = _input(*components, records=records, head=head, as_of=as_of)
    result = forecast(
        policy_input, TIER, records=records, cost_model=cost_model, as_of=as_of, base_tolerances=tolerances
    )
    assert result is not None
    return result


def _by_pair(result: Forecast) -> dict[tuple[str, str], Any]:
    return {(entry.business_service, entry.component): entry for entry in result.durations}


def _record(template: ExperimentRecord, record_id: str, *, started: datetime, durations: dict[str, float]):
    """A copy of `template` with a new id, start time and per-Business Service Disruption Durations."""
    data = template.model_dump(mode="json")
    data["record_id"] = record_id
    data["body"]["started_at"] = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    for result in data["body"]["results"]:
        result["disruption_duration_s"] = durations[result["business_service"]]
        result["passed"] = durations[result["business_service"]] <= result["impact_tolerance_s"]
    return ExperimentRecord.model_validate_json(json.dumps(data))


POSTGRES = next(r for r in FULL if r.record_id == POSTGRES_ID)


# The matrix rows and 14.3-UNIT-007..012.


@pytest.mark.covers("14.3:verify")
def test_a_measured_anchor_gives_one_entry_per_pair_with_the_worst_result_and_its_record():
    result = _forecast("postgres")
    pairs = _by_pair(result)
    assert list(pairs) == [("make-a-payment", "postgres"), ("view-balance", "postgres")]
    for entry in pairs.values():
        assert (entry.contained.low_s, entry.contained.high_s) == (12.0, 12.0)
        assert entry.contained.source.label == "measured"
        assert entry.contained.source.record_id == POSTGRES_ID and entry.contained.source.note is None


@pytest.mark.covers("14.3:verify")
def test_every_pair_of_one_component_shares_the_worst_result_across_its_business_services():
    newer = _record(
        POSTGRES,
        "01M95KKAG0F1XT0RE0000000Q1",
        started=datetime(2026, 12, 6, 11, 58, tzinfo=UTC),
        durations={"make-a-payment": 7.0, "view-balance": 31.5},
    )
    pairs = _by_pair(_forecast("postgres", records=(*FULL, newer)))
    assert {(e.contained.low_s, e.contained.high_s) for e in pairs.values()} == {(31.5, 31.5)}
    assert {e.contained.source.record_id for e in pairs.values()} == {newer.record_id}


@pytest.mark.covers("14.3:verify")
def test_a_zero_second_anchor_gives_zero_with_the_no_impact_note():
    calm = _record(
        POSTGRES,
        "01M95KKAG0F1XT0RE0000000Q2",
        started=datetime(2026, 12, 6, 11, 58, tzinfo=UTC),
        durations={"make-a-payment": 0.0, "view-balance": 0.0},
    )
    for entry in _forecast("postgres", records=(*FULL, calm)).durations:
        assert (entry.contained.low_s, entry.contained.high_s) == (0.0, 0.0)
        assert entry.contained.source.label == "measured" and entry.contained.source.record_id == calm.record_id
        assert entry.contained.source.note == NO_CUSTOMER_IMPACT


@pytest.mark.covers("14.3:verify")
def test_an_aborted_anchor_is_a_lower_bound_widened_to_the_abort_ceiling():
    # Both Results have a 180 s Impact Tolerance, so the abort ceiling is min(2 x 180, 600) = 360 s.
    for entry in _forecast("postgres", records=(*FULL, *ABORTED)).durations:
        assert (entry.contained.low_s, entry.contained.high_s) == (359.0, 360.0)
        assert entry.contained.source.label == "lower bound (aborted)"
        assert entry.contained.source.record_id == ABORTED_ID
        assert (entry.bad.low_s, entry.bad.high_s) == (360.0 * 2, 360.0 * 5)


@pytest.mark.covers("14.3:verify")
def test_a_record_that_started_after_as_of_is_not_the_anchor():
    future = _record(
        POSTGRES,
        "01M95KKAG0F1XT0RE0000000Q3",
        started=FIXED_AS_OF + timedelta(seconds=1),
        durations={"make-a-payment": 99.0, "view-balance": 99.0},
    )
    at = _record(
        POSTGRES,
        "01M95KKAG0F1XT0RE0000000Q4",
        started=FIXED_AS_OF,
        durations={"make-a-payment": 40.0, "view-balance": 40.0},
    )
    assert {e.contained.source.record_id for e in _forecast("postgres", records=(*FULL, future)).durations} == {
        POSTGRES_ID
    }
    assert {e.contained.source.record_id for e in _forecast("postgres", records=(*FULL, future, at)).durations} == {
        at.record_id
    }


@pytest.mark.covers("14.3:verify")
def test_an_untested_pair_takes_the_unmeasured_default_exactly():
    result = _forecast("config-svc", head=_graph(("make-a-payment", "view-balance")))
    assert len(result.durations) == 2
    for entry in result.durations:
        assert entry.component == "config-svc"
        assert (entry.contained.low_s, entry.contained.high_s) == (45.0, 700.0)
        assert entry.contained.source.model_dump() == {
            "label": "unmeasured",
            "record_id": None,
            "keys": ("unmeasured_default_s",),
            "note": None,
        }
        # No anchor: the ceiling comes from the base tolerances of the Blast Radius (180 s each), so 360 s.
        assert (entry.bad.low_s, entry.bad.high_s) == (720.0, 1800.0) and entry.bad.source.record_id is None


@pytest.mark.covers("14.3:verify")
def test_an_untested_pair_of_an_anchored_component_is_still_unmeasured():
    # The postgres record has no `make-a-payment` Result, so that pair is Untested while view-balance is measured.
    only_view = _record(
        POSTGRES,
        "01M95KKAG0F1XT0RE0000000Q5",
        started=datetime(2026, 12, 6, 11, 58, tzinfo=UTC),
        durations={"make-a-payment": 5.0, "view-balance": 5.0},
    )
    data = only_view.model_dump(mode="json")
    data["body"]["results"] = [r for r in data["body"]["results"] if r["business_service"] == "view-balance"]
    records = (ExperimentRecord.model_validate_json(json.dumps(data)),)
    pairs = _by_pair(_forecast("postgres", records=records))
    assert pairs[("make-a-payment", "postgres")].contained.source.label == "unmeasured"
    assert pairs[("view-balance", "postgres")].contained.source.label == "measured"


@pytest.mark.covers("14.3:verify")
def test_likely_is_one_probe_interval_plus_alerting_plus_rollback_labelled_assumed():
    for entry in _forecast("postgres", "config-svc", head=_graph(("view-balance",))).durations:
        assert (entry.likely.low_s, entry.likely.high_s) == (1 + 20 + 100, 1 + 90 + 400)
        assert entry.likely.source.model_dump() == {
            "label": "assumed",
            "record_id": None,
            "keys": ("alerting_delay_s", "manual_rollback_s"),
            "note": None,
        }


@pytest.mark.covers("14.3:verify")
def test_bad_is_the_anchor_abort_ceiling_times_the_fix_forward_multiplier():
    for entry in _forecast("postgres").durations:
        assert (entry.bad.low_s, entry.bad.high_s) == (360.0 * 2, 360.0 * 5)
        assert entry.bad.source.model_dump() == {
            "label": "assumed",
            "record_id": POSTGRES_ID,
            "keys": ("fix_forward_multiplier",),
            "note": None,
        }


@pytest.mark.covers("14.3:verify", "14.4:verify")
def test_bad_with_no_anchor_and_no_base_tolerance_uses_600_seconds_never_the_head_value():
    # The policy input's (head) Catalog gives 180 s; the base gives nothing, so nothing falls back to it.
    (entry,) = _forecast("config-svc", head=_graph(("make-a-payment",)), tolerances={}).durations
    assert (entry.bad.low_s, entry.bad.high_s) == (1200.0, 3000.0)
    assert entry.impact_tolerance_s is None and entry.beyond_tolerance is None


# Minutes beyond Impact Tolerance and the unpriced flags (story 14.4; 14.4-UNIT-001..003).


@pytest.mark.covers("14.4:verify")
def test_each_scenario_runs_past_the_base_tolerance_by_its_duration_less_the_tolerance():
    # Unanchored config-svc with a 50 s tolerance: contained 45-700 s, likely 121-491 s, bad 100 x 2-5 = 200-500 s.
    tolerances = {"make-a-payment": 50.0}
    (entry,) = _forecast("config-svc", head=_graph(("make-a-payment",)), tolerances=tolerances).durations
    assert entry.impact_tolerance_s == 50.0
    assert entry.beyond_tolerance is not None
    assert entry.beyond_tolerance.model_dump() == {
        "contained": {"low_s": 0.0, "high_s": 650.0},  # straddles the tolerance
        "likely": {"low_s": 71.0, "high_s": 441.0},
        "bad": {"low_s": 150.0, "high_s": 450.0},
    }


@pytest.mark.covers("14.4:verify")
def test_a_duration_within_tolerance_is_zero_seconds_beyond_it():
    for entry in _forecast("postgres").durations:  # measured 12 s against 180 s
        assert entry.beyond_tolerance is not None
        assert (entry.beyond_tolerance.contained.low_s, entry.beyond_tolerance.contained.high_s) == (0.0, 0.0)


@pytest.mark.covers("14.4:verify")
def test_the_unpriced_flags_are_named_in_order_whenever_a_pair_is_shown():
    flags = ("churn", "regulatory exposure", "partner impact", "opportunity", "human cost")
    assert _forecast("postgres").unpriced == flags
    assert _forecast("postgres", tolerances={}).unpriced == flags
    assert _forecast("postgres", cost_model=None).unpriced == ()
    assert _forecast("config-svc", head=_graph(config_svc=True)).unpriced == ()  # no pair, nothing priced


@pytest.mark.covers("14.3:verify")
def test_without_a_cost_model_the_forecast_holds_the_tier_alone():
    result = _forecast("postgres", cost_model=None)
    assert result.durations == () and result.cost_model_version is None and result.cost_model_statement is None


@pytest.mark.covers("14.3:verify")
def test_changed_components_that_reach_no_business_service_have_no_durations():
    result = _forecast("config-svc", head=_graph(config_svc=True))
    assert result.durations == () and result.cost_model_version == 1


@pytest.mark.covers("14.3:verify")
def test_the_forecast_never_re_scores_the_tier():
    result = _forecast("postgres")
    assert (result.tier, result.signals) == ("high", ())


# The source property (R-001); the oracle and determinism tests (R-008) are in test_forecast_oracle.py.

MIXED_HEAD = _graph(("make-a-payment", "view-balance"))
MIXED = ("postgres", "redis", "card-network", "config-svc")  # aborted, measured, measured (190 s), Untested
MIXED_RECORDS = (*FULL, *ABORTED)


@pytest.mark.covers("14.3:verify")
@pytest.mark.parametrize(
    "case",
    [("postgres",), ("redis", "card-network"), MIXED, ("api", "ledger-svc", "payments-svc")],
    ids=["postgres", "redis-card-network", "mixed", "services"],
)
def test_every_duration_has_a_source_that_names_a_record_or_cost_model_keys(case):
    result = _forecast(*case, records=MIXED_RECORDS, head=MIXED_HEAD)
    assert result.durations
    for entry in result.durations:
        for duration in (entry.contained, entry.likely, entry.bad):
            source = duration.source
            assert source.label in {"measured", "assumed", "unmeasured", "lower bound (aborted)"}
            assert source.record_id is not None or source.keys
            assert source.keys == tuple(sorted(source.keys))
            # Only a measurement may stand without a label that says it is not one.
            assert (source.label in {"measured", "lower bound (aborted)"}) == (not source.keys)


@pytest.mark.covers("14.3:verify")
@pytest.mark.parametrize(
    "durations",
    [
        {"alerting_delay_s": {"low": 2, "high": 1, "label": "x"}},
        {"alerting_delay_s": {"low": True, "high": 1, "label": "x"}},
        {"alerting_delay_s": {"low": -1, "high": 1, "label": "x"}},
        {"alerting_delay_s": {"low": 1, "high": 1, "label": ""}},
        {"breach_minutes": {"low": 1, "high": 1, "label": "x"}},
    ],
    ids=["low-above-high", "bool", "negative", "no-label", "unknown-key"],
)
def test_an_invalid_cost_model_is_refused(durations):
    document = json.loads(json.dumps(COST_MODEL_DOC))
    document["durations"] |= durations
    with pytest.raises(ValueError, match="validation error for CostModel"):
        CostModel.model_validate(document)


def test_the_repo_cost_model_is_valid_and_says_it_is_invented():
    model = CostModel.model_validate(yaml.safe_load((ROOT / "cost-model.yaml").read_text(encoding="utf-8")))
    assert "invented for a synthetic estate" in model.statement
