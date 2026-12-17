"""`core.forecast` and `core.check`: priced Failure Scenarios, expected cost and worst case (story 14.5)."""

from __future__ import annotations

import copy
import json
from typing import Any

import jsonschema
import pytest
import yaml

from recoverable.core import forecast_section
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.forecast import forecast
from recoverable.core.model.forecast import SCENARIOS, CostModel, Forecast, SecondsRange
from recoverable.core.policy_input import TierResult
from tests.builders import config_svc_graph
from tests.conftest import FIXED_AS_OF
from tests.support import forecast_oracle
from tests.support.forecast import (
    CATALOG,
    COST_MODEL,
    COST_MODEL_DOC,
    MIXED,
    MIXED_HEAD,
    MIXED_RECORDS,
    ROOT,
    TOLERANCES,
    assess_forecast,
    forecast_input,
)

pytestmark = pytest.mark.p1

FIGURES = (*SCENARIOS, "expected", "worst_case")
SHIPPED = yaml.safe_load((ROOT / "cost-model.yaml").read_text(encoding="utf-8"))

CALM_RECORD_ID = "01M95KKAG0F1XT0RE00000000J"  # postgres, 12 s against a 180 s Impact Tolerance


def _r(low: float, high: float) -> dict[str, Any]:
    return {"low": low, "high": high, "label": "assumed"}


def _service(payments: float, recapture: tuple[float, float], customers: float, credits: list) -> dict[str, Any]:
    return {
        "payments_per_minute": _r(payments, payments * 3),
        "fee_per_payment": _r(1, 2),
        "recapture_rate": _r(*recapture),
        "affected_customers": _r(customers, customers * 2),
        "sla_credits": [{"beyond_min": beyond, **_r(low, high)} for beyond, low, high in credits],
    }


# Distinct values, so a figure taken from the wrong key cannot pass.
PRICING: dict[str, Any] = {
    "currency": "GBP",
    "failure_probability": {"low": _r(0.01, 0.02), "medium": _r(0.05, 0.1), "high": _r(0.2, 0.4)},
    "scenario_weights": {
        "low": {"contained": 0.7, "likely": 0.2, "bad": 0.1, "label": "placeholder"},
        "medium": {"contained": 0.6, "likely": 0.3, "bad": 0.1, "label": "placeholder"},
        "high": {"contained": 0.5, "likely": 0.3, "bad": 0.2, "label": "placeholder"},
    },
    "business_services": {
        "make-a-payment": _service(100, (0.5, 0.75), 1000, [(0, 10, 20), (5, 300, 400), (15, 5000, 6000)]),
        "view-balance": _service(7, (0.1, 0.2), 3000, [(1, 11, 13)]),
    },
    "components": {
        "card-network": {"recapture_rate": _r(0.9, 0.95)},
        "redis": {"data_repair_hours": {"contained": _r(1, 2), "likely": _r(3, 5), "bad": _r(7, 11)}},
    },
    "support": {"contacts_per_customer_minute": _r(0.002, 0.004), "cost_per_contact": _r(3, 9)},
    "productivity": {"headcount": _r(6, 12), "hourly_rate": _r(30, 50), "degradation_factor": _r(0.25, 0.5)},
    "incident_labor": {
        "responders": {"contained": _r(1, 2), "likely": _r(3, 4), "bad": _r(5, 9)},
        "loaded_hourly_rate": _r(80, 120),
        "follow_up_multiplier": _r(1.5, 2.5),
    },
    "infra": {"contained": _r(1, 2), "likely": _r(30, 40), "bad": _r(500, 700)},
}
PRICED_DOC: dict[str, Any] = {**COST_MODEL_DOC, "pricing": PRICING}
IRREVERSIBLE = ({"id": "irreversible-change", "message": "destroys data"},)


def _model(edit=None, doc: dict[str, Any] = PRICED_DOC) -> CostModel:
    document = copy.deepcopy(doc)
    if edit is not None:
        edit(document["pricing"])
    return CostModel.model_validate(document)


def _priced(
    *components: str,
    edit=None,
    doc=PRICED_DOC,
    tier: str = "high",
    signals=(),
    records=MIXED_RECORDS,
    head=MIXED_HEAD,
    tolerances=TOLERANCES,
) -> Forecast:
    result = forecast(
        forecast_input(*components, records=records, head=head),
        TierResult("1.0.0", tier, signals),
        records=records,
        cost_model=_model(edit, doc),
        as_of=FIXED_AS_OF,
        base_tolerances=tolerances,
    )
    assert result is not None
    return result


def _ends(money) -> tuple[float, float]:
    return money.low, money.high


def _assert_matches_oracle(result: Forecast, doc: dict[str, Any], tier: str, irreversible: bool) -> None:
    assert result.cost is not None
    as_json = json.loads(canonical_json_bytes(result.model_dump(mode="json")))
    expected = forecast_oracle.money_figures(as_json["durations"], doc, tier, irreversible=irreversible)
    for name in FIGURES:
        assert _ends(getattr(result.cost, name)) == pytest.approx(expected[name], abs=0.006), name


@pytest.mark.p0
@pytest.mark.covers("14.5:AC-1")
@pytest.mark.parametrize("tier", ["low", "medium", "high"])
@pytest.mark.parametrize("signals", [(), IRREVERSIBLE], ids=["reversible", "irreversible"])
@pytest.mark.parametrize("doc", [PRICED_DOC, SHIPPED], ids=["distinct", "shipped"])
def test_the_oracle_recomputes_every_money_figure_from_its_records_and_cost_model_lines(doc, signals, tier):
    tolerances = {"make-a-payment": 50.0}  # view-balance has none in the base
    cases = ((MIXED, TOLERANCES, 6), (MIXED, tolerances, 6), (("postgres",), tolerances, 2))
    for components, tolerance, pairs in cases:
        result = _priced(*components, doc=doc, tier=tier, signals=signals, tolerances=tolerance)
        by_id = {record.record_id: record for record in MIXED_RECORDS}
        policy_input = forecast_input(*components, records=MIXED_RECORDS, head=MIXED_HEAD)
        radius = {c["component"]: c["blast_radius"] for c in policy_input["changed_components"]}
        assert len(result.durations) == pairs
        for entry in result.model_dump(mode="json")["durations"]:
            fallback = [tolerance[s] for s in radius[entry["component"]] if s in tolerance]
            assert forecast_oracle.figures(entry) == forecast_oracle.recompute(entry, by_id, doc, fallback)
        assert result.cost is not None
        as_json = result.model_dump(mode="json")
        assert forecast_oracle.service_breaches(as_json["durations"], tolerance) == {
            s["business_service"]: None
            if s["contained"] is None
            else forecast_oracle.breach_figures({"beyond_tolerance": s})
            for s in as_json["cost"]["services"]
        }
        _assert_matches_oracle(result, doc, tier, bool(signals))


@pytest.mark.covers("14.5:verify")
def test_one_unmeasured_pair_prices_from_the_cost_model_by_hand():
    # config-svc, make-a-payment only, no tolerance; contained 45-700 s from the unmeasured default.
    result = _priced("config-svc", head=config_svc_graph("make-a-payment"), tolerances={})
    assert result.cost is not None
    low_min, high_min = 45 / 60, 700 / 60
    low = 100 * 1 * (1 - 0.75) * low_min + 1000 * 0.002 * 3 * low_min
    low += 6 * 30 * 0.25 * low_min / 60 + 1 * low_min / 60 * 80 * 1.5 + 1
    high = 300 * 2 * (1 - 0.5) * high_min + 2000 * 0.004 * 9 * high_min
    high += 12 * 50 * 0.5 * high_min / 60 + 2 * high_min / 60 * 120 * 2.5 + 2
    assert _ends(result.cost.contained) == (round(low, 2), round(high, 2))


@pytest.mark.covers("14.5:verify")
def test_expected_is_probability_times_the_weighted_scenarios_and_worst_is_bad_unweighted():
    cost = _priced("postgres").cost
    assert cost is not None
    for end, probability in ((0, 0.2), (1, 0.4)):
        weighted = 0.5 * _ends(cost.contained)[end] + 0.3 * _ends(cost.likely)[end] + 0.2 * _ends(cost.bad)[end]
        assert _ends(cost.expected)[end] == pytest.approx(probability * weighted, abs=0.01)
    assert cost.worst_case == cost.bad


@pytest.mark.covers("14.5:verify")
def test_a_band_or_weight_changed_in_the_data_moves_the_figures():
    before = _priced("postgres").cost

    def band(pricing):
        pricing["failure_probability"]["high"] = _r(0.4, 0.8)

    def weights(pricing):
        pricing["scenario_weights"]["high"] = {"contained": 0, "likely": 0, "bad": 1, "label": "x"}

    doubled, all_bad = _priced("postgres", edit=band).cost, _priced("postgres", edit=weights).cost
    assert before is not None and doubled is not None and all_bad is not None
    assert _ends(doubled.expected) == pytest.approx(tuple(2 * v for v in _ends(before.expected)), abs=0.02)
    assert _ends(all_bad.expected) == pytest.approx((0.2 * before.bad.low, 0.4 * before.bad.high), abs=0.01)


@pytest.mark.covers("14.5:verify")
def test_an_irreversible_change_moves_the_whole_likely_weight_to_bad():
    reversible, irreversible = _priced("postgres").cost, _priced("postgres", signals=IRREVERSIBLE).cost
    assert reversible is not None and irreversible is not None
    assert not reversible.irreversible and irreversible.irreversible
    weights = irreversible.weights
    assert (weights.contained, weights.likely, weights.bad) == (0.5, 0.0, 0.5)
    assert irreversible.expected.low > reversible.expected.low
    assert irreversible.bad == reversible.bad


@pytest.mark.covers("14.5:verify")
def test_card_network_alone_uses_its_recapture_override():
    cost = _priced("card-network").cost
    assert cost is not None
    assert "components.card-network.recapture_rate" in cost.likely.keys
    assert "business_services.make-a-payment.recapture_rate" not in cost.likely.keys

    def no_override(pricing):
        del pricing["components"]["card-network"]

    plain = _priced("card-network", edit=no_override).cost
    assert plain is not None and plain.likely.low > cost.likely.low and plain.likely.high > cost.likely.high


@pytest.mark.covers("14.5:verify")
def test_with_postgres_too_the_larger_normal_recapture_pair_wins():
    both = _priced("card-network", "postgres").cost

    def stronger_override(pricing):
        pricing["components"]["card-network"]["recapture_rate"] = _r(1, 1)

    unchanged = _priced("card-network", "postgres", edit=stronger_override).cost
    assert both is not None and unchanged is not None
    # The postgres pair recaptures less, so it sets the lost payments whatever card-network recaptures.
    assert _ends(both.likely) == _ends(unchanged.likely)
    assert "business_services.make-a-payment.recapture_rate" in both.likely.keys


@pytest.mark.covers("14.5:verify")
@pytest.mark.parametrize(
    ("beyond_min", "credit"), [(0, 10), (4, 10), (5, 300), (20, 5000)], ids=["first", "below", "second", "third"]
)
def test_the_credit_is_the_highest_step_strictly_below_the_minutes_beyond_tolerance(beyond_min, credit):
    def cost_with(steps):
        def edit(pricing):
            pricing["business_services"]["make-a-payment"]["sla_credits"] = steps

        # The contained duration is made exactly `beyond_min` minutes past a 60 s tolerance, plus a hair.
        doc = copy.deepcopy(PRICED_DOC)
        seconds = 60 + beyond_min * 60 + 1
        doc["durations"]["unmeasured_default_s"] = _r(seconds, seconds)
        cost = _priced(
            "config-svc",
            head=config_svc_graph("make-a-payment"),
            tolerances={"make-a-payment": 60.0},
            doc=doc,
            edit=edit,
        ).cost
        assert cost is not None
        return cost.contained.low

    steps = PRICING["business_services"]["make-a-payment"]["sla_credits"]
    assert cost_with(steps) - cost_with([]) == pytest.approx(credit, abs=0.01)


@pytest.mark.covers("14.5:verify")
def test_within_tolerance_is_no_credit_and_zero_beyond():
    calm = _priced("postgres", records=tuple(r for r in MIXED_RECORDS if r.record_id == CALM_RECORD_ID))
    assert calm.cost is not None
    payment = calm.cost.services[0]
    assert payment.contained is not None and (payment.contained.low_s, payment.contained.high_s) == (0.0, 0.0)

    def no_credits(pricing):
        for inputs in pricing["business_services"].values():
            inputs["sla_credits"] = []

    records = tuple(r for r in MIXED_RECORDS if r.record_id == CALM_RECORD_ID)
    without = _priced("postgres", records=records, edit=no_credits).cost
    assert without is not None and _ends(without.contained) == _ends(calm.cost.contained)


@pytest.mark.covers("14.5:verify")
def test_a_measured_zero_contained_scenario_still_charges_the_one_time_infra():
    calm = next(r for r in MIXED_RECORDS if r.record_id == CALM_RECORD_ID)
    data = calm.model_dump(mode="json")
    for result in data["body"]["results"]:
        result["disruption_duration_s"] = 0.0
    records = (type(calm).model_validate_json(json.dumps(data)),)
    cost = _priced("postgres", records=records).cost
    assert cost is not None
    assert _ends(cost.contained) == (1.0, 2.0)
    assert cost.contained.label == "assumed" and cost.contained.record_ids == (calm.record_id,)


@pytest.mark.covers("14.5:verify")
def test_every_money_figure_has_a_label_and_names_its_keys_and_records():
    cost = _priced(*MIXED).cost
    assert cost is not None
    assert cost.contained.label == cost.expected.label == "unmeasured"  # config-svc is Untested
    assert cost.likely.label == cost.bad.label == cost.worst_case.label == "assumed"
    for name in FIGURES:
        money = getattr(cost, name)
        assert money.keys and money.keys == tuple(sorted(money.keys))
        assert money.record_ids == tuple(sorted(money.record_ids))
    assert cost.contained.record_ids and not cost.likely.record_ids
    assert "components.redis.data_repair_hours.likely" in cost.likely.keys and "infra.likely" in cost.likely.keys
    assert {"failure_probability.high", "scenario_weights.high"} <= set(cost.expected.keys)


@pytest.mark.covers("14.5:verify")
def test_an_unmeasured_contained_scenario_with_no_weight_does_not_make_the_expected_cost_unmeasured():
    def edit(pricing):
        pricing["scenario_weights"]["high"] = {"contained": 0, "likely": 0.5, "bad": 0.5, "label": "x"}

    cost = _priced("config-svc", edit=edit, head=config_svc_graph("make-a-payment")).cost
    assert cost is not None
    assert (cost.contained.label, cost.expected.label) == ("unmeasured", "assumed")
    assert not any(key.startswith("infra.contained") for key in cost.expected.keys)


@pytest.mark.covers("14.5:verify")
def test_a_service_with_no_pricing_entry_or_no_tolerance_is_named_and_not_priced_for_it():
    def only_balance(pricing):
        del pricing["business_services"]["make-a-payment"]

    cost = _priced("postgres", edit=only_balance, tolerances={"make-a-payment": 50.0}).cost
    assert cost is not None
    assert cost.services_without_pricing == ("make-a-payment",)
    assert not any("make-a-payment" in key for key in cost.bad.keys)
    assert not any(key.endswith("sla_credits") for key in cost.bad.keys)
    assert [s.impact_tolerance_s for s in cost.services] == [50.0, None]
    text = "\n".join(forecast_section._cost_text(cost, "high"))
    assert "`make-a-payment` has no `pricing.business_services` entry" in text
    assert "`view-balance` has no base Impact Tolerance, so no SLA credits" in text


@pytest.mark.covers("14.5:verify")
def test_no_pricing_or_no_pair_has_no_cost():
    unpriced = forecast(
        forecast_input("postgres"),
        TierResult("1.0.0", "high", ()),
        records=MIXED_RECORDS,
        cost_model=COST_MODEL,
        as_of=FIXED_AS_OF,
        base_tolerances=TOLERANCES,
    )
    assert unpriced is not None and unpriced.cost is None
    nothing = _priced("config-svc", head=config_svc_graph())
    assert nothing.durations == () and nothing.cost is None


@pytest.mark.p0
@pytest.mark.covers("14.5:verify")
def test_runs_with_shuffled_records_give_byte_identical_json_that_fits_the_schema():
    def raw(records):
        return canonical_json_bytes(_priced(*MIXED, records=records).model_dump(mode="json"))

    first = raw(MIXED_RECORDS)
    assert first == raw(MIXED_RECORDS) == raw(tuple(reversed(MIXED_RECORDS)))
    jsonschema.validate(json.loads(first), json.loads((ROOT / "schemas/forecast.schema.json").read_text("utf-8")))
    assert canonical_json_bytes(Forecast.model_validate_json(first).model_dump(mode="json")) == first


@pytest.mark.covers("14.5:AC-2")
def test_every_money_figure_is_printed_as_a_labelled_range_beside_each_breach():
    result = _priced(*MIXED, signals=IRREVERSIBLE, tolerances={"make-a-payment": 50.0})
    cost = result.cost
    assert cost is not None
    text = forecast_section.render(result, graph_unchanged=False)
    block = text.split(forecast_section.COST_LEAD)[1].split(forecast_section.UNPRICED_LEAD)[0]
    rows = [line for line in block.splitlines() if line.startswith("| ") and "GBP" in line]
    assert [row.split(" | ")[0] for row in rows] == [
        "| Contained",
        "| Likely",
        "| Bad",
        "| Expected cost",
        "| Worst case (bad, not weighted)",
    ]
    for row, name in zip(rows, FIGURES, strict=True):
        money = getattr(cost, name)
        _, _, figure, payment, balance = [cell.strip() for cell in row.strip("|").split("|")]
        assert figure == f"GBP {money.low:,.2f}\u2013{money.high:,.2f} ({money.label})"
        assert payment.endswith(" min") and balance == forecast_section.NO_BASE_TOLERANCE
    # Irreversible: the likely weight is 0, so the expected row spans contained and bad alone.
    payment_cells = [row.strip("|").split("|")[3].strip() for row in rows]
    contained, bad, expected = cost.services[0].contained, cost.services[0].bad, payment_cells[3]
    assert contained is not None and bad is not None
    span = SecondsRange(low_s=min(contained.low_s, bad.low_s), high_s=max(contained.high_s, bad.high_s))
    assert expected == forecast_section._beyond_minutes(span)
    assert payment_cells[4] == payment_cells[2]
    assert "| Likely | 0.0% |" in block
    assert "whole likely weight moves to bad" in block
    assert forecast_section.INVENTED in block
    band = cost.failure_probability
    assert (
        f"Failure probability at tier High: 20.0%\u201340.0% ({band.label}). Scenario weights: {cost.weights.label}."
        in block
    )


@pytest.mark.covers("14.5:verify")
def test_equal_ends_are_both_printed_and_the_section_renders_from_the_json_alone():
    result = _priced("postgres", records=tuple(r for r in MIXED_RECORDS if r.record_id == CALM_RECORD_ID))
    assert result.cost is not None
    money = result.cost.contained.model_copy(update={"low": 3.0, "high": 3.0})
    assert forecast_section._money(money, "USD") == "USD 3.00\u20133.00 (assumed)"
    raw = canonical_json_bytes(result.model_dump(mode="json"))
    assert forecast_section.render(Forecast.model_validate_json(raw), False) == forecast_section.render(result, False)


@pytest.mark.covers("14.5:verify")
def test_the_cost_never_changes_whether_the_check_gates():
    priced = assess_forecast(cost_model=_model(), base_catalog=CATALOG)
    unpriced = assess_forecast(cost_model=COST_MODEL, base_catalog=CATALOG)
    assert priced.forecast is not None and priced.forecast.cost is not None
    assert unpriced.forecast is not None and unpriced.forecast.cost is None
    assert priced.gates is unpriced.gates is False


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda p: p["scenario_weights"]["low"].update(bad=0.3), "not 1"),
        (lambda p: p["failure_probability"]["high"].update(high=1.5), "is above 1"),
        (lambda p: p["business_services"]["make-a-payment"]["recapture_rate"].update(high=1.5), "is above 1"),
        (lambda p: p["components"]["card-network"]["recapture_rate"].update(high=1.5), "is above 1"),
        (lambda p: p["productivity"]["degradation_factor"].update(high=1.5), "is above 1"),
        (lambda p: p["infra"]["bad"].update(low=900), "is above high"),
        (lambda p: p["business_services"]["make-a-payment"]["sla_credits"][1].update(beyond_min=0), "does not rise"),
        (lambda p: p["business_services"]["make-a-payment"]["sla_credits"][1].update(low=1), "does not rise"),
        (lambda p: p.pop("infra"), "infra"),
        (lambda p: p["business_services"]["view-balance"].pop("sla_credits"), "sla_credits"),
        (lambda p: p["components"]["redis"]["data_repair_hours"].pop("bad"), "bad"),
        (lambda p: p.update(churn=1), "churn"),
    ],
)
def test_an_incomplete_or_invalid_pricing_block_is_refused(edit, match):
    with pytest.raises(ValueError, match=match):
        _model(edit)


@pytest.mark.parametrize("pricing", [None, {}], ids=["empty", "no-keys"])
def test_a_present_but_empty_pricing_block_is_refused(pricing):
    with pytest.raises(ValueError, match="pricing"):
        CostModel.model_validate({**COST_MODEL_DOC, "pricing": pricing})


def test_the_shipped_pricing_has_the_stated_bands():
    pricing = CostModel.model_validate(SHIPPED).pricing
    assert pricing is not None
    bands = pricing.failure_probability
    assert [(b.low, b.high) for b in (bands.low, bands.medium, bands.high)] == [(0.01, 0.02), (0.05, 0.1), (0.2, 0.4)]


def test_every_shipped_pricing_key_names_a_component_or_business_service_of_the_estate():
    pricing = CostModel.model_validate(SHIPPED).pricing
    assert pricing is not None
    catalog = yaml.safe_load((ROOT / "services.yaml").read_text(encoding="utf-8"))
    assert set(pricing.components) <= set(catalog["components"])
    assert set(pricing.business_services) == set(catalog["services"])
