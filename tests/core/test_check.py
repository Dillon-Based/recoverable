"""`core.check.assess`: the Assessment of a change from a base to a head graph, with Policies faked."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_slos
from recoverable.core import check
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.catalog import parse_catalog
from recoverable.core.check import (
    BREACH_LEAD,
    DURATIONS_LEAD,
    MARKER,
    NO_CHANGE,
    NOTHING_PRICED,
    POLICY_URL,
    SCORES_THE_PLAN,
    Assessment,
    InvalidGraph,
    TierResultCount,
    assess,
    score,
)
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.forecast import NO_CUSTOMER_IMPACT, CostModel, Duration, DurationSource, Forecast, Signal
from recoverable.core.model.graph import Graph
from recoverable.core.model.slo import SliPoint
from recoverable.core.policy_input import PolicyFinding, TierResult
from recoverable.core.policy_input import build as build_policy_input
from tests.builders import component, dependency
from tests.fakes import FakePolicyEvaluator

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
TEMPLATES = {
    str(path.relative_to(ROOT / "templates/runbook")): path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "templates/runbook").rglob("*.j2"))
}
CATALOG = parse_catalog(yaml.safe_load((ROOT / "tests/fixtures/services-180.yaml").read_text(encoding="utf-8")))
RECORDS = load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed")

pytestmark = pytest.mark.p1


def _graph(extra: tuple[str, ...] = ()) -> Graph:
    data = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
    if extra:
        data["components"].append(component("config-svc"))
    for service in extra:
        data["dependencies"].append(dependency(service, "config-svc"))
    return Graph.model_validate_json(json.dumps(data))


BASE = _graph()
HEAD = _graph(("make-a-payment", "view-balance"))


ADVISORY = PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component other")
GATING = PolicyFinding("demo-tag", "1.0.0", "gating", "untagged aws_s3_bucket.x")


def _assess(head: Graph = HEAD, records=RECORDS, findings=(), base: Graph = BASE, **kwargs) -> Assessment:
    evaluate = FakePolicyEvaluator(*findings)
    return assess(base, head, CATALOG, evaluate, as_of=AS_OF, templates=TEMPLATES, records=records, **kwargs)


def _comment(head: Graph = HEAD, records=RECORDS, findings=()) -> str:
    return _assess(head, records, findings).comment


@pytest.mark.covers("6.1:AC-1", "6.5:verify")
def test_added_dependency_shows_in_every_section():
    text = _comment()
    assert text.startswith(f"{MARKER}\n")
    untested = text.split("## Untested Dependencies")[1].split("\n## ")[0]
    assert untested.count("\n- `config-svc`") == 2
    assert "### `make-a-payment`" in untested and "### `view-balance`" in untested
    risks = text.split("## Concentration Risks")[1]
    assert "- `config-svc`: `make-a-payment`, `view-balance`" in risks
    diffs = text.split("## Runbook Diffs")[1].split("\n## ")[0]
    assert diffs.count("```diff") == 2 and diffs.count("+- `config-svc`") == 2


@pytest.mark.covers("6.1:AC-2")
def test_no_change_is_the_marker_and_one_line():
    text = _comment(BASE)
    assert text == f"{MARKER}\n{NO_CHANGE}\n"
    assert "##" not in text


def test_failed_result_is_not_untested():
    text = _comment(BASE, RECORDS)
    assert "Untested" not in text
    assert "`card-network`" not in text
    assert "Untested" in _comment(BASE, [])


def test_preexisting_concentration_risks_are_not_listed():
    text = _comment()
    risks = text.split("## Concentration Risks")[1]
    for component_id in ("api", "postgres", "ledger-svc"):
        assert f"`{component_id}`:" not in risks


def test_output_is_deterministic():
    assert _comment() == _comment(records=list(reversed(RECORDS)))


@pytest.mark.covers("11.1:verify")
def test_policy_findings_follow_concentration_risks_one_line_each():
    findings = (
        PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component card-network"),
        ADVISORY,
    )
    text = _comment(findings=findings)
    assert text.index("## Concentration Risks") < text.index("## Policy Findings")
    tail = text.split("## Policy Findings\n\n")[1]
    assert tail == (
        "- `third-party-added` (advisory): added Third-Party Component card-network\n"
        "- `third-party-added` (advisory): added Third-Party Component other\n"
    )


@pytest.mark.covers("11.1:verify")
def test_no_findings_leave_no_policy_section():
    assert "Policy Findings" not in _comment()
    assert _comment(BASE) == f"{MARKER}\n{NO_CHANGE}\n"


@pytest.mark.covers("11.1:verify")
def test_a_gating_finding_gates_and_adds_the_failed_line():
    assessment = _assess(findings=(ADVISORY, GATING))
    assert assessment.gates
    assert assessment.findings == (ADVISORY, GATING)
    assert "- **GATING** `demo-tag` (gating): untagged aws_s3_bucket.x\n" in assessment.comment
    assert assessment.comment.endswith("**The check failed because of the gating Policy Findings above.**\n")


@pytest.mark.covers("11.1:verify")
@pytest.mark.parametrize("findings", [(), (ADVISORY,)], ids=["none", "advisory"])
def test_no_gating_finding_does_not_gate(findings):
    assessment = _assess(findings=findings)
    assert not assessment.gates
    assert "The check failed" not in assessment.comment


@pytest.mark.covers("11.1:verify")
def test_the_evaluator_gets_the_policy_input_document_of_the_same_change():
    resource = {"address": "aws_s3_bucket.x", "type": "aws_s3_bucket", "tags_all": {}}
    evaluate = FakePolicyEvaluator()
    records = list(reversed(RECORDS))
    assess(
        BASE, HEAD, CATALOG, evaluate, as_of=AS_OF, templates=TEMPLATES, records=records, planned_resources=[resource]
    )
    assert evaluate.inputs == [build_policy_input(BASE, HEAD, CATALOG, AS_OF, RECORDS, [resource])]


def _without(service: str) -> Graph:
    return BASE.model_copy(update={"dependencies": [d for d in BASE.dependencies if d.business_service != service]})


@pytest.mark.parametrize("side", ["base", "head"])
def test_a_graph_without_a_catalogued_service_is_named_by_side_before_any_policy_runs(side):
    evaluate = FakePolicyEvaluator()
    broken = _without("view-balance")
    base, head = (broken, BASE) if side == "base" else (BASE, broken)
    with pytest.raises(InvalidGraph, match="'view-balance' has no Dependencies") as raised:
        assess(base, head, CATALOG, evaluate, as_of=AS_OF, templates=TEMPLATES)
    assert raised.value.side == side
    assert evaluate.inputs == []


def test_an_evaluator_error_passes_through():
    failure = RuntimeError("rules engine down")
    with pytest.raises(RuntimeError) as raised:
        assess(BASE, HEAD, CATALOG, FakePolicyEvaluator(error=failure), as_of=AS_OF, templates=TEMPLATES)
    assert raised.value is failure


SLOS = load_slos(ROOT / "slo/slos.yaml").slos


def _latency(bad: int, *, seeded: bool = False, total: int = 20) -> tuple[SliPoint, ...]:
    day = date(2026, 12, 6)
    return tuple(
        SliPoint(
            schema_version=1,
            sli="check-latency",
            day=day - timedelta(days=n % 10),
            run_id=n + 1,
            value=200.0 if n < bad else 60.0,
            good=n >= bad,
            as_of=datetime(2026, 12, 6, 12, tzinfo=UTC),
            seeded=seeded,
        )
        for n in range(total)
    )


def _budget(points, head: Graph = BASE, findings=()) -> str:
    return _assess(head, RECORDS, findings, slos=SLOS, points=points).comment


POLICY_LINE = f"See the [error budget policy]({POLICY_URL}) for the response."


@pytest.mark.covers("13.1:verify")
def test_exhausted_check_latency_is_the_error_budget_section_after_the_no_change_line():
    assert _budget(_latency(2)) == (
        f"{MARKER}\n{NO_CHANGE}\n\n## Error budget\n\n"
        "- `check-latency`: attainment 90.0% against a target of 95.0%; budget exhausted\n\n"
        f"{POLICY_LINE}\n"
    )


@pytest.mark.covers("13.1:verify")
def test_seeded_exhausting_history_is_labelled_seeded():
    text = _budget(_latency(2, seeded=True))
    assert "- `check-latency`: attainment 90.0% against a target of 95.0%; budget exhausted (seeded)\n" in text


@pytest.mark.covers("13.1:verify")
@pytest.mark.parametrize(
    "points", [(), _latency(0), _latency(1, total=40)], ids=["no-points", "all-good", "budget-left"]
)
def test_healthy_history_has_no_error_budget_section(points):
    assert _budget(points) == f"{MARKER}\n{NO_CHANGE}\n"


@pytest.mark.covers("13.1:verify")
def test_any_slo_can_trigger_the_section():
    day = date(2026, 12, 6)
    stale = tuple(
        SliPoint(
            schema_version=1,
            sli="evidence-freshness",
            day=day - timedelta(days=n),
            run_id=None,
            value=1.0,
            good=False,
            as_of=datetime(2026, 12, 6, 23, tzinfo=UTC),
            seeded=False,
        )
        for n in range(3)
    )
    text = _budget(stale)
    assert "- `evidence-freshness`: attainment 0.0% against a target of 95.0%; budget exhausted\n" in text
    assert "`check-latency`" not in text


@pytest.mark.covers("13.1:verify")
def test_error_budget_section_comes_after_policy_findings():
    text = _budget(_latency(2), head=HEAD, findings=(ADVISORY,))
    assert text.startswith(f"{MARKER}\n\n## Runbook Diffs")
    assert NO_CHANGE not in text
    assert text.index("## Policy Findings") < text.index("## Error budget")
    assert text.endswith(f"{POLICY_LINE}\n")


@pytest.mark.covers("13.1:AC-1", "13.1:verify")
def test_the_policy_file_exists_at_the_path_in_the_url():
    prefix = "https://github.com/Dillon-Based/recoverable/blob/main/"
    assert POLICY_URL.startswith(prefix)
    policy = (ROOT / POLICY_URL.removeprefix(prefix)).read_text(encoding="utf-8")
    assert "`policies/`" in policy and "`slo/slos.yaml`" in policy and "above 0" in policy
    assert "Reliability work on the Resilience Check comes first" in policy


# The Change Cost Forecast section (story 14.1), with the tier result faked.

TIER_DATA = {"version": 1, "stateful_types": ["aws_db_instance"], "force_replace": {"aws_db_instance": ["db_name"]}}
PG_BASE = {"aws_db_instance.postgres": {"type": "aws_db_instance", "component": "postgres", "values": {"db_name": "a"}}}
PG_HEAD = {"aws_db_instance.postgres": {"type": "aws_db_instance", "component": "postgres", "values": {"db_name": "b"}}}
HIGH = TierResult(
    "1.0.0",
    "high",
    ({"id": "stateful-replace", "message": "replace of stateful aws_db_instance.postgres on Component postgres"},),
)
FORECAST = "\n## Change Cost Forecast\n\n"
HIGH_TEXT = (
    "Change Risk Tier: **High** (`change-risk-tier` 1.0.0)\n\n"
    "- `stateful-replace`: replace of stateful aws_db_instance.postgres on Component postgres\n"
)


def _forecast(
    head: Graph = BASE, tiers=(HIGH,), tier_data=TIER_DATA, planned=(PG_BASE, PG_HEAD), **kwargs
) -> Assessment:
    evaluate = FakePolicyEvaluator(*kwargs.pop("findings", ()), tiers=tiers)
    return assess(
        BASE,
        head,
        CATALOG,
        evaluate,
        as_of=AS_OF,
        templates=TEMPLATES,
        records=kwargs.pop("records", RECORDS),
        base_planned=planned[0],
        head_planned=planned[1],
        tier_data=tier_data,
        **kwargs,
    )


@pytest.mark.covers("14.1:verify")
def test_a_forecast_with_no_other_section_keeps_the_no_change_line_then_says_what_the_tier_scores():
    assessment = _forecast()
    assert assessment.forecast == Forecast.model_validate(
        {"change_risk_tier_version": "1.0.0", "tier": "high", "signals": (Signal.model_validate(HIGH.signals[0]),)}
    )
    assert assessment.comment == f"{MARKER}\n{NO_CHANGE}\n{FORECAST}{SCORES_THE_PLAN}\n\n{HIGH_TEXT}"


@pytest.mark.covers("14.1:verify")
def test_a_low_tier_shows_no_signal_list():
    assessment = _forecast(tiers=(TierResult("1.0.0", "low", ()),))
    assert assessment.comment.endswith(
        f"{FORECAST}{SCORES_THE_PLAN}\n\nChange Risk Tier: **Low** (`change-risk-tier` 1.0.0)\n"
    )


@pytest.mark.covers("14.1:AC-1", "14.1:verify")
@pytest.mark.parametrize(
    ("head", "findings", "budget"),
    [(BASE, (), False), (BASE, (), True), (HEAD, (ADVISORY, GATING), False), (HEAD, (ADVISORY,), True)],
    ids=["no-change", "budget-only", "graph-change-and-findings", "everything"],
)
def test_the_comment_without_a_forecast_is_an_exact_prefix_of_the_comment_with_it(head, findings, budget):
    extra = {"slos": SLOS, "points": _latency(2)} if budget else {}
    without = _forecast(head, tiers=(), tier_data=None, findings=findings, **extra)
    with_forecast = _forecast(head, findings=findings, **extra)

    assert without.forecast is None and with_forecast.forecast is not None
    assert with_forecast.comment.startswith(without.comment)
    tail = with_forecast.comment.removeprefix(without.comment)
    assert tail.startswith(FORECAST) and tail.endswith(HIGH_TEXT)
    # Only a comment that says nothing about Business Service resilience explains what the tier scores.
    assert (SCORES_THE_PLAN in tail) == (head is BASE)
    assert with_forecast.gates == without.gates == any(f.severity == "gating" for f in findings)


@pytest.mark.covers("14.1:verify")
def test_a_high_tier_never_gates():
    assert not _forecast().gates


@pytest.mark.covers("14.1:verify")
@pytest.mark.parametrize(
    "planned",
    [({}, {}), (PG_BASE, PG_BASE), ({}, {"aws_iam_role.x": {"type": "aws_iam_role", "component": None, "values": {}}})],
    ids=["no-plans", "no-change", "untagged-only"],
)
def test_no_planned_change_to_a_component_has_no_forecast(planned):
    tiers = (TierResult("1.0.0", "low", ()),)
    assessment = _forecast(tiers=tiers, planned=planned)
    assert assessment.forecast is None
    assert assessment.comment == f"{MARKER}\n{NO_CHANGE}\n"


@pytest.mark.covers("14.1:verify")
@pytest.mark.parametrize(
    ("tier_data", "tiers", "match"),
    [
        (TIER_DATA, (), "0 change-risk-tier results with tier data"),
        (TIER_DATA, (HIGH, HIGH), "2 change-risk-tier results with tier data"),
        (None, (HIGH,), "1 change-risk-tier result"),
    ],
    ids=["none-with-data", "two-with-data", "one-without-data"],
)
def test_a_tier_result_count_the_tier_data_rules_out_is_an_internal_error(tier_data, tiers, match):
    with pytest.raises(TierResultCount, match=match):
        _forecast(tiers=tiers, tier_data=tier_data)


@pytest.mark.covers("14.1:verify")
def test_score_gives_the_findings_and_the_forecast_assess_puts_in_its_comment():
    planned = (PG_BASE, PG_HEAD)
    kwargs = {"as_of": AS_OF, "records": RECORDS, "base_planned": planned[0], "head_planned": planned[1]}
    scored = score(BASE, BASE, CATALOG, FakePolicyEvaluator(ADVISORY, tiers=(HIGH,)), tier_data=TIER_DATA, **kwargs)
    assessment = _forecast(findings=(ADVISORY,))
    assert scored.findings == (ADVISORY,)
    assert scored.forecast == assessment.forecast is not None


@pytest.mark.covers("14.1:verify")
def test_score_has_no_forecast_without_tier_data():
    scored = score(BASE, BASE, CATALOG, FakePolicyEvaluator(tiers=()), as_of=AS_OF, records=RECORDS)
    assert scored.forecast is None and scored.findings == ()


def test_score_rejects_a_graph_the_catalog_does_not_fit_before_any_policy_runs():
    broken = BASE.model_copy(update={"dependencies": []})
    with pytest.raises(InvalidGraph) as raised:
        score(BASE, broken, CATALOG, FakePolicyEvaluator(), as_of=AS_OF)
    assert raised.value.side == "head"


@pytest.mark.covers("14.1:AC-2")
def test_the_forecast_dumps_to_identical_canonical_json_that_fits_its_schema():
    first, second = _forecast().forecast, _forecast(records=list(reversed(RECORDS))).forecast
    assert first is not None and second is not None
    raw = canonical_json_bytes(first.model_dump(mode="json"))
    assert raw == canonical_json_bytes(second.model_dump(mode="json"))
    schema = json.loads((ROOT / "schemas/forecast.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(json.loads(raw), schema)
    assert json.loads(raw) == {
        "change_risk_tier_version": "1.0.0",
        "tier": "high",
        "signals": [{"id": "stateful-replace", "message": HIGH.signals[0]["message"]}],
        "durations": [],
        "cost_model_version": None,
        "cost_model_statement": None,
        "unpriced": [],
        "cost": None,
    }


# The Failure Scenario durations in the section (story 14.3).

COST_MODEL = CostModel.model_validate(
    {
        "version": 1,
        "statement": "every range in it is invented for a synthetic estate.",
        "durations": {
            "alerting_delay_s": {"low": 30, "high": 120, "label": "assumed"},
            "manual_rollback_s": {"low": 60, "high": 300, "label": "assumed"},
            "fix_forward_multiplier": {"low": 3, "high": 6, "label": "assumed"},
            "unmeasured_default_s": {"low": 30, "high": 600, "label": "unmeasured"},
        },
    }
)
ABORTED = load_records(ROOT / "tests/fixtures/ledgers/one-aborted-result")
CONFIG_SVC = {"aws_ecs_service.config_svc": {"type": "aws_ecs_service", "component": "config-svc", "values": {}}}
TABLE_HEAD = "| Business Service | Component | Contained | Likely | Bad |\n| --- | --- | --- | --- | --- |\n"
STATEMENT = "`cost-model.yaml` version 1: every range in it is invented for a synthetic estate.\n"


def _row(service: str, component: str, contained: str, bad: str) -> str:
    likely = "91\u2013421 s (assumed, `alerting_delay_s`, `manual_rollback_s`)"
    return f"| `{service}` | `{component}` | {contained} | {likely} | {bad} |\n"


@pytest.mark.covers("14.3:AC-3", "14.3:verify")
def test_each_duration_is_printed_with_its_label_beside_it_then_the_cost_model_statement():
    assessment = _forecast(
        HEAD,
        records=[*RECORDS, *ABORTED],
        planned=(PG_BASE, PG_HEAD | CONFIG_SVC),
        cost_model=COST_MODEL,
        base_catalog=CATALOG,
    )
    aborted, untested = "01M95KKAG0F1XT0RE00000000N", "(unmeasured, `unmeasured_default_s`)"
    rows = (
        _row(
            "make-a-payment",
            "config-svc",
            f"30\u2013600 s {untested}",
            "1080\u20132160 s (assumed, `fix_forward_multiplier`)",
        ),
        _row(
            "make-a-payment",
            "postgres",
            f"359\u2013360 s (lower bound (aborted), record `{aborted}`)",
            f"1080\u20132160 s (assumed, record `{aborted}`, `fix_forward_multiplier`)",
        ),
        _row(
            "view-balance",
            "config-svc",
            f"30\u2013600 s {untested}",
            "1080\u20132160 s (assumed, `fix_forward_multiplier`)",
        ),
        _row(
            "view-balance",
            "postgres",
            f"359\u2013360 s (lower bound (aborted), record `{aborted}`)",
            f"1080\u20132160 s (assumed, record `{aborted}`, `fix_forward_multiplier`)",
        ),
    )
    assert f"{HIGH_TEXT}\n{DURATIONS_LEAD}\n\n{TABLE_HEAD}{''.join(rows)}\n{STATEMENT}\n" in assessment.comment


@pytest.mark.covers("14.3:verify")
def test_a_zero_second_anchor_prints_the_no_impact_note():
    calm = RECORDS[3].model_dump(mode="json")  # postgres, 12 s
    assert calm["body"]["target_component"] == "postgres"
    for result in calm["body"]["results"]:
        result["disruption_duration_s"] = 0.0
    records = [*RECORDS[:3], type(RECORDS[3]).model_validate_json(json.dumps(calm)), *RECORDS[4:]]
    comment = _forecast(records=records, cost_model=COST_MODEL).comment
    assert f"| 0 s (measured, record `{calm['record_id']}`; {NO_CUSTOMER_IMPACT}) |" in comment


BREACH_HEAD = (
    "| Business Service | Component | Impact Tolerance | Contained | Likely | Bad |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)


def _with_tolerance(seconds: float | None, service: str = "view-balance") -> Catalog:
    """CATALOG with `service`'s Impact Tolerance replaced, or removed when `seconds` is None."""
    changed = CATALOG.services[service]
    tolerance = None if seconds is None else changed.impact_tolerance.model_copy(update={"seconds": seconds})
    services = {**CATALOG.services, service: changed.model_copy(update={"impact_tolerance": tolerance})}
    return CATALOG.model_copy(update={"services": services})


@pytest.mark.covers("14.4:AC-1", "14.4:verify")
def test_the_breach_table_follows_the_statement_and_the_unpriced_flags_come_last():
    base_catalog = _with_tolerance(None)
    assessment = _forecast(cost_model=COST_MODEL, base_catalog=base_catalog)
    # postgres: 12 s measured, 91-421 s likely, bad 360 x 3-6 = 1080-2160 s; 180 s tolerance.
    rows = (
        "| `make-a-payment` | `postgres` | 180 s | 0 min (measured) | 0\u20134 min (assumed) "
        "| 15\u201333 min (assumed) |\n"
        "| `view-balance` | `postgres` | none | no base Impact Tolerance | no base Impact Tolerance "
        "| no base Impact Tolerance |\n"
    )
    flags = "Unpriced, so in no figure here: churn, regulatory exposure, partner impact, opportunity, human cost.\n"
    assert assessment.comment.endswith(f"{STATEMENT}\n{BREACH_LEAD}\n\n{BREACH_HEAD}{rows}\n{flags}")
    assert not assessment.gates


@pytest.mark.covers("14.4:verify")
@pytest.mark.parametrize(
    ("tolerance", "cell"),
    [(12.0, "0 min"), (11.0, "<0.1 min"), (6.0, "0.1 min")],
    ids=["at-tolerance", "one-second-beyond", "six-seconds-beyond"],
)
def test_a_breach_too_small_to_round_never_prints_as_zero(tolerance, cell):
    comment = _forecast(cost_model=COST_MODEL, base_catalog=_with_tolerance(tolerance)).comment
    assert f"| `view-balance` | `postgres` | {tolerance:.0f} s | {cell} (measured) |" in comment


@pytest.mark.covers("14.4:verify")
def test_without_a_base_catalog_the_head_catalog_never_stands_in():
    forecast = _forecast(cost_model=COST_MODEL).forecast
    assert forecast is not None and forecast.durations
    assert all(e.impact_tolerance_s is None and e.beyond_tolerance is None for e in forecast.durations)


@pytest.mark.covers("14.3:verify")
def test_without_a_cost_model_the_section_is_the_tier_alone():
    assert _forecast(cost_model=None).comment == f"{MARKER}\n{NO_CHANGE}\n{FORECAST}{SCORES_THE_PLAN}\n\n{HIGH_TEXT}"


@pytest.mark.covers("14.3:verify")
def test_changed_components_that_reach_no_business_service_say_nothing_is_priced():
    data = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
    data["components"].append(component("config-svc"))  # no Business Service depends on it
    head = Graph.model_validate_json(json.dumps(data))
    assessment = _forecast(head, planned=({}, CONFIG_SVC), cost_model=COST_MODEL)
    assert assessment.forecast is not None and assessment.forecast.durations == ()
    assert assessment.comment.endswith(f"{HIGH_TEXT}\n{NOTHING_PRICED}\n")
    assert assessment.forecast.unpriced == ()
    assert not assessment.gates


@pytest.mark.covers("14.3:AC-2", "14.3:verify")
def test_the_section_renders_from_the_forecast_canonical_json_alone():
    assessment = _forecast(
        HEAD,
        records=[*RECORDS, *ABORTED],
        planned=(PG_BASE, PG_HEAD | CONFIG_SVC),
        cost_model=COST_MODEL,
        base_catalog=CATALOG,
    )
    assert assessment.forecast is not None
    raw = canonical_json_bytes(assessment.forecast.model_dump(mode="json"))
    text = check._forecast_text(Forecast.model_validate_json(raw), graph_unchanged=False)
    assert assessment.comment.endswith(f"\n## Change Cost Forecast\n\n{text}\n")


@pytest.mark.covers("14.3:verify")
def test_a_range_that_rounds_to_one_figure_prints_one_figure():
    source = DurationSource(label="lower bound (aborted)", record_id="01M95KKAG0F1XT0RE00000000N", keys=())
    duration = Duration(low_s=359.96, high_s=360.0, source=source)
    assert check._duration(duration) == "360 s (lower bound (aborted), record `01M95KKAG0F1XT0RE00000000N`)"
    wider = Duration(low_s=359.9, high_s=360.0, source=source)
    assert check._duration(wider).startswith("359.9\u2013360 s ")


# Tier-control findings end the forecast section (story 14.6).

CANARY = PolicyFinding(
    "tier-control-canary",
    "1.0.0",
    "advisory",
    "Change Risk Tier high expects a canary: add the `canary` label to the pull request once it has one",
)
CONTROLS = f"\nExpected controls (advisory):\n\n- `{CANARY.policy_id}` (advisory): {CANARY.message}\n"


@pytest.mark.covers("14.6:AC-2", "14.6:verify")
@pytest.mark.parametrize(
    ("head", "findings"),
    [(BASE, ()), (HEAD, (ADVISORY,))],
    ids=["graph-unchanged", "graph-change-and-findings"],
)
def test_tier_control_findings_end_the_forecast_section_and_change_nothing_before_it(head, findings):
    without = _forecast(head, findings=findings)
    with_controls = _forecast(head, findings=(*findings, CANARY))

    assert with_controls.comment == without.comment + CONTROLS
    assert CANARY in with_controls.findings and not with_controls.gates
    if head is BASE:
        assert with_controls.comment.startswith(f"{MARKER}\n{NO_CHANGE}\n{FORECAST}{SCORES_THE_PLAN}\n\n")
        assert "## Policy Findings" not in with_controls.comment


@pytest.mark.covers("14.6:verify")
def test_without_a_forecast_a_tier_control_finding_falls_back_to_policy_findings():
    assessment = _forecast(tiers=(), tier_data=None, findings=(CANARY,))

    assert assessment.forecast is None
    assert (
        assessment.comment == f"{MARKER}\n\n## Policy Findings\n\n- `{CANARY.policy_id}` (advisory): {CANARY.message}\n"
    )


@pytest.mark.covers("14.6:verify")
def test_a_gating_tier_control_finding_stays_in_policy_findings_and_says_the_check_failed():
    gating = PolicyFinding(CANARY.policy_id, CANARY.version, "gating", CANARY.message)
    assessment = _forecast(findings=(gating,))

    assert assessment.gates
    policy_findings = assessment.comment.split("## Policy Findings\n\n")[1].split("\n## ")[0]
    assert f"- **GATING** `{gating.policy_id}` (gating): {gating.message}" in policy_findings
    assert "The check failed because of the gating Policy Findings above." in policy_findings
    assert "Expected controls (advisory):" not in assessment.comment
