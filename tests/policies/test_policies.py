"""The shipped Policies judging real changes: `core.check.assess` with the Conftest adapter, in-process.

Each case runs the real Rego through `ConftestEvaluator`; no CLI process is started. The command's own
contract (paths, exit codes, posting, `--policies`) stays in tests/cli/.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest
import yaml

from recoverable.adapters.conftest import ConftestEvaluator
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.terraform import planned_resources, planned_values
from recoverable.cli.inputs import load_inputs
from recoverable.core import check as check_module
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.catalog import CatalogInvalid, parse_catalog
from recoverable.core.check import MARKER, NO_CHANGE, SCORES_THE_PLAN, Assessment, TierResultCount, assess
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph
from tests.builders import component, dependency
from tests.support import plans
from tests.support.policies import (
    POLICIES,
    policies_before_the_tier,
    policies_with_tier_data,
    policies_with_two_tier_policies,
    policies_without_the_tier_policy,
    promoted_policies,
)

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
CATALOG_YAML = yaml.safe_load((ROOT / "tests/fixtures/services-180.yaml").read_text(encoding="utf-8"))
CATALOG = parse_catalog(CATALOG_YAML, complete=False)
RECORDS = load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed")
TEMPLATES = {
    str(path.relative_to(ROOT / "templates/runbook")): path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "templates/runbook").rglob("*.j2"))
}
GRAPH_DATA = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
BASE = Graph.model_validate_json(json.dumps(GRAPH_DATA))

pytestmark = pytest.mark.p1


def _head(*, components=(), dependencies=()) -> Graph:
    data = json.loads(json.dumps(GRAPH_DATA))
    data["components"].extend(components)
    data["dependencies"].extend(dependencies)
    return Graph.model_validate_json(json.dumps(data))


CONFIG_SVC_HEAD = _head(
    components=[component("config-svc")],
    dependencies=[dependency(service, "config-svc") for service in ("make-a-payment", "view-balance")],
)
THIRD_PARTY_HEAD = _head(components=[component("ledger-api", third_party=True)])


def _assess(head: Graph = BASE, *, catalog: Catalog = CATALOG, policies: Path = POLICIES, resources=()) -> Assessment:
    return assess(
        BASE,
        head,
        catalog,
        ConftestEvaluator(policies),
        as_of=AS_OF,
        templates=TEMPLATES,
        records=RECORDS,
        planned_resources=resources,
    )


def _ids(assessment: Assessment) -> set[str]:
    return {finding.policy_id for finding in assessment.findings}


@pytest.mark.covers("6.1:AC-1", "11.3:verify")
def test_a_new_concentration_risk_is_an_advisory_finding_naming_its_business_services():
    assessment = _assess(CONFIG_SVC_HEAD)
    assert not assessment.gates
    assert (
        "- `concentration-risk-new-or-widened` (advisory): new Concentration Risk config-svc: make-a-payment, view-balance"
        in assessment.comment
    )


@pytest.mark.covers("11.1:verify")
def test_added_third_party_is_one_advisory_finding():
    assessment = _assess(THIRD_PARTY_HEAD)
    assert not assessment.gates
    assert assessment.comment.endswith(
        "## Policy Findings\n\n- `third-party-added` (advisory): added Third-Party Component ledger-api\n"
    )


@pytest.mark.covers("11.1:verify", "11.2:verify", "11.4:verify", "11.5:verify")
def test_an_unchanged_estate_with_a_complete_catalog_has_no_findings():
    assessment = _assess()
    assert assessment.findings == ()
    assert "Policy Findings" not in assessment.comment


@pytest.mark.covers("11.2:verify")
def test_services_below_80_are_named_advisory_findings():
    assessment = _assess(CONFIG_SVC_HEAD)
    assert not assessment.gates
    assert (
        "- `coverage-below-80` (advisory): Business Service make-a-payment has Coverage 5/7 (71%), below 80%\n"
        "- `coverage-below-80` (advisory): Business Service view-balance has Coverage 3/4 (75%), below 80%\n"
    ) in assessment.comment


@pytest.mark.parametrize(("field", "missing"), [("probe", "Probe"), ("impact_tolerance", "Impact Tolerance")])
@pytest.mark.covers("11.4:verify")
def test_catalog_entry_missing_a_field_is_an_advisory_finding_while_a_complete_catalog_refuses_it(field, missing):
    data = json.loads(json.dumps(CATALOG_YAML))
    del data["services"]["view-balance"][field]
    assessment = _assess(catalog=parse_catalog(data, complete=False))
    assert not assessment.gates
    assert f"- `catalog-entry-incomplete` (advisory): Business Service view-balance has no {missing}\n" in (
        assessment.comment
    )
    with pytest.raises(CatalogInvalid, match="view-balance"):
        parse_catalog(data)


def _plan_with(tmp_path: Path, *, tags_all: dict | None) -> Path:
    """The committed plan plus one S3 bucket whose `tags_all` is `tags_all`, or with no such key when None."""
    document = plans.with_planned_resource(
        json.loads(plans.COMMITTED_PLAN.read_text(encoding="utf-8")), "aws_s3_bucket.stray", tags_all
    )
    path = tmp_path / "head-plan.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


UNTAGGED = "- `demo-tag-missing` (advisory): planned resource aws_s3_bucket.stray has no recoverable:demo tag"


@pytest.mark.covers("11.5:verify")
def test_untagged_planned_resource_is_a_named_advisory_finding(tmp_path):
    assessment = _assess(resources=planned_resources(_plan_with(tmp_path, tags_all={"team": "x"})))
    assert not assessment.gates
    assert UNTAGGED in assessment.comment


@pytest.mark.covers("11.5:verify")
@pytest.mark.parametrize(
    "tags_all", [None, {"recoverable:demo": "true"}, "committed"], ids=["untaggable", "tagged", "committed-plan"]
)
def test_tagged_or_untaggable_resources_and_the_committed_plan_give_no_demo_tag_finding(tmp_path, tags_all):
    plan = plans.COMMITTED_PLAN if tags_all == "committed" else _plan_with(tmp_path, tags_all=tags_all)
    assert "demo-tag-missing" not in _ids(_assess(resources=planned_resources(plan)))


@pytest.mark.covers("11.6:verify", "14.6:verify")
def test_every_shipped_policy_declares_advisory():
    policies = sorted(
        rego
        for rego in POLICIES.glob("*.rego")
        if not rego.name.endswith("_test.rego") and rego.name not in ("lib.rego", "change_risk_tier.rego")
    )
    # A new Policy joins this list, so the check below can never pass by finding nothing.
    assert [rego.stem for rego in policies] == [
        "catalog",
        "concentration",
        "coverage",
        "demo_tag",
        "third_party_added",
        "tier_control_canary",
        "tier_control_deploy_window",
        "tier_control_rollback_tested",
    ]
    for rego in policies:
        text = rego.read_text(encoding="utf-8")
        assert 'severity := "advisory"' in text and "gating" not in text, rego.name
    # The tier Policy gives no Policy Finding, so it declares no severity and can never gate.
    tier = (POLICIES / "change_risk_tier.rego").read_text(encoding="utf-8")
    assert "severity" not in tier and "gating" not in tier


@pytest.mark.covers("11.6:verify")
def test_promoting_policy_d_changes_one_line_and_makes_the_untagged_change_gate(tmp_path):
    copy = promoted_policies(tmp_path)
    before = (POLICIES / "demo_tag.rego").read_text(encoding="utf-8").splitlines()
    after = (copy / "demo_tag.rego").read_text(encoding="utf-8").splitlines()
    assert [(a, b) for a, b in zip(before, after, strict=True) if a != b] == [
        ('severity := "advisory"', 'severity := "gating"')
    ]
    resources = planned_resources(_plan_with(tmp_path, tags_all={"team": "x"}))

    shipped = _assess(resources=resources)
    promoted = _assess(resources=resources, policies=copy)

    assert not shipped.gates and UNTAGGED in shipped.comment and "GATING" not in shipped.comment
    assert promoted.gates
    assert (
        "- **GATING** `demo-tag-missing` (gating): planned resource aws_s3_bucket.stray has no recoverable:demo tag"
        in promoted.comment
    )
    assert "The check failed because of the gating Policy Findings" in promoted.comment


# The Change Cost Forecast: the shipped change-risk-tier Policy over planned values of real plans (story 14.1).


def _tier_data(policies: Path = POLICIES) -> dict | None:
    return load_inputs(tier_data=policies / "change-risk-tier.yaml").tier_data


# Labels that show every control, so the forecast's own tests see no tier-control finding (story 14.6 tests those).
ALL_CONTROLS = ("rollback-tested", "canary", "deploy-window")


def _forecast_assess(
    tmp_path: Path,
    head: dict,
    policies: Path = POLICIES,
    graph: Graph = BASE,
    *,
    labels: Iterable[str] = ALL_CONTROLS,
    base: dict | None = None,
) -> Assessment:
    path = tmp_path / "head-plan.json"
    path.write_text(json.dumps(head), encoding="utf-8")
    base_path = plans.COMMITTED_PLAN
    if base is not None:
        base_path = tmp_path / "base-plan.json"
        base_path.write_text(json.dumps(base), encoding="utf-8")
    return assess(
        BASE,
        graph,
        CATALOG,
        ConftestEvaluator(policies),
        as_of=AS_OF,
        templates=TEMPLATES,
        records=RECORDS,
        planned_resources=planned_resources(path),
        base_planned=planned_values(base_path),
        head_planned=planned_values(path),
        tier_data=_tier_data(policies),
        labels=labels,
    )


FORECAST = "\n## Change Cost Forecast\n\n"

REPLACE_SIGNAL = {
    "id": "stateful-replace",
    "message": "replace of stateful aws_db_instance.postgres on Component postgres",
}
IRREVERSIBLE_SIGNAL = {
    "id": "irreversible-change",
    "message": "replace of aws_db_instance.postgres on Component postgres destroys its data, "
    "so reverting the change does not restore it",
}
ALL_REACHED_SIGNAL = {
    "id": "all-business-services-reached",
    "message": "the changed Components reach every Business Service: make-a-payment, view-balance",
}


def _listed(*signals: dict) -> str:
    return "".join(f"- `{s['id']}`: {s['message']}\n" for s in signals)


def _with_resources(component_id: str, count: int = 1) -> dict:
    """The committed plan plus `count` new resources of one Component."""
    head = plans.committed()
    head["planned_values"]["root_module"]["resources"].extend(
        plans.resource(f"aws_sqs_queue.extra_{i}", component_id) for i in range(count)
    )
    return head


@pytest.mark.covers("14.1:AC-1", "14.2:verify")
def test_a_postgres_replace_scores_high_with_a_signal_naming_the_resource_and_component(tmp_path):
    assessment = _forecast_assess(tmp_path, plans.with_postgres_replaced(plans.committed()))

    assert assessment.forecast is not None and assessment.forecast.tier == "high"
    assert not assessment.gates
    assert assessment.comment == (
        f"{MARKER}\n{NO_CHANGE}\n{FORECAST}{SCORES_THE_PLAN}\n\n"
        "Change Risk Tier: **High** (`change-risk-tier` 2.0.0)\n\n"
        + _listed(ALL_REACHED_SIGNAL, IRREVERSIBLE_SIGNAL, REPLACE_SIGNAL)
    )


@pytest.mark.covers("14.1:verify")
def test_a_postgres_update_has_no_stateful_signal_and_is_medium_for_reaching_every_business_service(tmp_path):
    assessment = _forecast_assess(tmp_path, plans.with_postgres_identifier(plans.committed()))

    assert assessment.forecast is not None and assessment.forecast.tier == "medium"
    assert assessment.comment.endswith(
        f"{FORECAST}{SCORES_THE_PLAN}\n\nChange Risk Tier: **Medium** (`change-risk-tier` 2.0.0)\n\n"
        + _listed(ALL_REACHED_SIGNAL)
    )


@pytest.mark.covers("14.1:verify", "14.2:verify")
def test_a_change_that_fires_no_signal_scores_low(tmp_path):
    assessment = _forecast_assess(tmp_path, _with_resources("batch"))

    assert assessment.forecast is not None
    assert assessment.forecast.tier == "low" and assessment.forecast.signals == ()
    assert assessment.comment.endswith(
        f"{FORECAST}{SCORES_THE_PLAN}\n\nChange Risk Tier: **Low** (`change-risk-tier` 2.0.0)\n"
    )


def _config_svc(tmp_path: Path, policies: Path = POLICIES) -> Assessment:
    return _forecast_assess(tmp_path, plans.with_config_svc(plans.committed()), policies, CONFIG_SVC_HEAD)


@pytest.mark.covers("14.2:verify")
def test_a_new_shared_untested_component_scores_high_and_the_section_names_each_signal(tmp_path):
    assessment = _config_svc(tmp_path)

    assert not assessment.gates
    assert assessment.comment.endswith(
        "Change Risk Tier: **High** (`change-risk-tier` 2.0.0)\n\n"
        + _listed(
            ALL_REACHED_SIGNAL,
            {
                "id": "concentration-risk-new-or-widened",
                "message": "new Concentration Risk config-svc: make-a-payment, view-balance",
            },
            *(
                {
                    "id": "untested-or-failing-dependency",
                    "message": f"Untested Dependency of {service} on changed Component config-svc",
                }
                for service in ("make-a-payment", "view-balance")
            ),
        )
    )


@pytest.mark.covers("14.2:verify")
def test_an_added_third_party_alone_scores_medium(tmp_path):
    assessment = _forecast_assess(tmp_path, _with_resources("ledger-api"), graph=THIRD_PARTY_HEAD)

    assert assessment.comment.endswith(
        "Change Risk Tier: **Medium** (`change-risk-tier` 2.0.0)\n\n"
        "- `third-party-added`: added Third-Party Component ledger-api\n"
    )


@pytest.mark.covers("14.2:verify")
def test_a_large_change_alone_scores_low_and_is_listed(tmp_path):
    assessment = _forecast_assess(tmp_path, _with_resources("batch", 10))

    assert assessment.comment.endswith(
        "Change Risk Tier: **Low** (`change-risk-tier` 2.0.0)\n\n"
        "- `large-change`: large change: 10 planned resource changes, at least 10\n"
    )


@pytest.mark.covers("14.2:verify")
def test_editing_the_combining_rule_in_the_tier_data_moves_a_tier_with_no_rego_change(tmp_path):
    raised = policies_with_tier_data(tmp_path / "a", lambda d: d["combine"]["thresholds"].update(high=100))
    heavier = policies_with_tier_data(tmp_path / "b", lambda d: d["combine"]["points"].update({"large-change": 3}))
    large = _with_resources("batch", 10)

    assert _config_svc(tmp_path, raised).forecast.tier == "medium"  # ty: ignore[unresolved-attribute]
    assert _forecast_assess(tmp_path, large, heavier).forecast.tier == "high"  # ty: ignore[unresolved-attribute]


@pytest.mark.covers("14.2:verify")
@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.pop("large_change_resources"),
        lambda d: d.pop("combine"),
        lambda d: d["combine"].pop("thresholds"),
        lambda d: d["combine"]["points"].pop("third-party-added"),
    ],
    ids=["no-large-change-size", "no-combine", "no-thresholds", "no-points-for-one-signal"],
)
def test_incomplete_tier_data_gives_no_tier_result_never_a_low(tmp_path, edit):
    with pytest.raises(TierResultCount, match=r"^0 change-risk-tier results"):
        _forecast_assess(tmp_path, _with_resources("batch"), policies_with_tier_data(tmp_path, edit))


@pytest.mark.covers("14.1:verify")
@pytest.mark.parametrize("head", ["platform-only", "no-change"])
def test_a_platform_only_change_or_no_change_has_no_section(tmp_path, head):
    document = plans.with_platform_change(plans.committed()) if head == "platform-only" else plans.committed()

    assessment = _forecast_assess(tmp_path, document)

    assert assessment.forecast is None
    assert assessment.comment == f"{MARKER}\n{NO_CHANGE}\n"


@pytest.mark.covers("14.1:AC-1", "14.1:verify")
def test_a_base_from_before_the_tier_gives_the_comment_of_today_byte_for_byte(tmp_path):
    old = policies_before_the_tier(tmp_path)
    assert _tier_data(old) is None
    head = plans.with_postgres_replaced(plans.committed())

    before = _forecast_assess(tmp_path, head, old)
    after = _forecast_assess(tmp_path, head)

    assert before.forecast is None and before.comment == f"{MARKER}\n{NO_CHANGE}\n"
    assert after.comment.startswith(before.comment) and after.comment != before.comment


@pytest.mark.covers("14.1:verify")
@pytest.mark.parametrize(
    ("broken", "count"), [(policies_without_the_tier_policy, 0), (policies_with_two_tier_policies, 2)]
)
def test_policies_that_give_other_than_one_tier_result_with_tier_data_are_an_internal_error(tmp_path, broken, count):
    with pytest.raises(TierResultCount, match=f"^{count} change-risk-tier results"):
        _forecast_assess(tmp_path, plans.with_postgres_replaced(plans.committed()), broken(tmp_path))


@pytest.mark.covers("14.1:AC-2")
def test_the_forecast_from_the_shipped_policies_dumps_to_identical_canonical_json_that_fits_its_schema(tmp_path):
    head = plans.with_postgres_replaced(plans.committed())

    first = _forecast_assess(tmp_path, head).forecast
    second = _forecast_assess(tmp_path, head).forecast

    assert first is not None and second is not None
    raw = canonical_json_bytes(first.model_dump(mode="json"))
    assert raw == canonical_json_bytes(second.model_dump(mode="json"))
    schema = json.loads((ROOT / "schemas/forecast.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(json.loads(raw), schema)
    assert json.loads(raw) == {
        "change_risk_tier_version": "2.0.0",
        "tier": "high",
        "signals": [ALL_REACHED_SIGNAL, IRREVERSIBLE_SIGNAL, REPLACE_SIGNAL],
        # No cost model was given, so the Forecast holds the tier alone (story 14.3).
        "durations": [],
        "cost_model_version": None,
        "cost_model_statement": None,
        "unpriced": [],
        "cost": None,
    }


# Tier controls from the pull request's labels (story 14.6).


def _control_findings(assessment: Assessment) -> list[str]:
    return [line for line in assessment.comment.splitlines() if line.startswith("- `tier-control-")]


def _control(control: str, tier: str, name: str) -> str:
    return (
        f"- `tier-control-{control}` (advisory): Change Risk Tier {tier} expects {name}: "
        f"add the `{control}` label to the pull request once it has one"
    )


HIGH_FINDINGS = [
    _control("canary", "high", "a canary"),
    _control("deploy-window", "high", "a staffed deploy window"),
    _control("rollback-tested", "high", "a tested rollback"),
]


@pytest.mark.covers("14.6:verify")
def test_a_high_change_without_labels_has_three_advisory_tier_control_findings(tmp_path):
    assessment = _forecast_assess(tmp_path, plans.with_postgres_replaced(plans.committed()), labels=())

    assert not assessment.gates
    assert _control_findings(assessment) == HIGH_FINDINGS
    assert {f.severity for f in assessment.findings if f.policy_id.startswith("tier-control-")} == {"advisory"}


@pytest.mark.covers("14.6:AC-1", "14.6:verify")
def test_every_label_clears_the_findings_and_leaves_the_tier_signals_and_forecast_json_unchanged(tmp_path):
    head = plans.with_postgres_replaced(plans.committed())

    bare = _forecast_assess(tmp_path, head, labels=())
    labelled = _forecast_assess(tmp_path, head, labels=["deploy-window", "canary", "rollback-tested", "bug"])

    assert _control_findings(labelled) == []
    assert bare.forecast is not None and labelled.forecast is not None
    assert canonical_json_bytes(bare.forecast.model_dump(mode="json")) == canonical_json_bytes(
        labelled.forecast.model_dump(mode="json")
    )
    # The findings end the forecast section; everything else, the tier and its signals included, is unchanged.
    assert bare.comment == labelled.comment + "\nExpected controls (advisory):\n\n" + "\n".join(HIGH_FINDINGS) + "\n"
    assert NO_CHANGE in bare.comment and SCORES_THE_PLAN in bare.comment
    assert "## Policy Findings" not in bare.comment


@pytest.mark.covers("14.6:verify")
@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        ((), HIGH_FINDINGS),
        (("bug", "docs"), HIGH_FINDINGS),
        (("canary",), [HIGH_FINDINGS[1], HIGH_FINDINGS[2]]),
        (("rollback-tested", "deploy-window"), [HIGH_FINDINGS[0]]),
    ],
    ids=["none", "unrelated", "canary-only", "all-but-canary"],
)
def test_each_missing_control_is_one_finding(tmp_path, labels, expected):
    assessment = _forecast_assess(tmp_path, plans.with_postgres_replaced(plans.committed()), labels=labels)
    assert _control_findings(assessment) == expected


@pytest.mark.covers("14.6:verify")
def test_a_medium_change_expects_only_a_tested_rollback(tmp_path):
    assessment = _forecast_assess(tmp_path, plans.with_postgres_identifier(plans.committed()), labels=())

    assert assessment.forecast is not None and assessment.forecast.tier == "medium"
    assert _control_findings(assessment) == [_control("rollback-tested", "medium", "a tested rollback")]


@pytest.mark.covers("14.6:verify")
def test_a_low_change_expects_no_control(tmp_path):
    assessment = _forecast_assess(tmp_path, _with_resources("batch"), labels=())

    assert assessment.forecast is not None and assessment.forecast.tier == "low"
    assert _control_findings(assessment) == []


@pytest.mark.covers("14.6:verify")
def test_a_high_tier_from_an_untagged_stateful_replace_has_no_finding_and_no_section(tmp_path):
    base = plans.with_planned_resource(plans.committed(), "aws_db_instance.stray", None)
    head = plans.with_planned_resource(plans.committed(), "aws_db_instance.stray", None)
    head["planned_values"]["root_module"]["resources"][-1]["values"]["storage_encrypted"] = True

    assessment = _forecast_assess(tmp_path, head, base=base, labels=())

    assert assessment.forecast is None
    assert assessment.comment == f"{MARKER}\n{NO_CHANGE}\n"


@pytest.mark.covers("14.6:verify")
def test_tier_data_without_controls_gives_no_tier_control_finding(tmp_path):
    old = policies_with_tier_data(tmp_path, lambda d: d.pop("controls"))
    assert _tier_data(old)["controls"] is None  # ty: ignore[not-subscriptable]

    assessment = _forecast_assess(tmp_path, plans.with_postgres_replaced(plans.committed()), old, labels=())

    assert assessment.forecast is not None and assessment.forecast.tier == "high"
    assert _control_findings(assessment) == []


@pytest.mark.covers("14.6:verify")
def test_a_base_without_tier_data_gives_no_tier_control_finding(tmp_path):
    assessment = _forecast_assess(
        tmp_path, plans.with_postgres_replaced(plans.committed()), policies_before_the_tier(tmp_path), labels=()
    )

    assert assessment.forecast is None and _control_findings(assessment) == []


@pytest.mark.covers("14.6:verify")
def test_core_forecast_never_receives_labels(tmp_path, monkeypatch):
    seen: list[dict] = []
    real = check_module.build_forecast

    def spy(policy_input, *args, **kwargs):
        seen.append(policy_input)
        return real(policy_input, *args, **kwargs)

    monkeypatch.setattr(check_module, "build_forecast", spy)
    _forecast_assess(tmp_path, plans.with_postgres_replaced(plans.committed()), labels=["canary"])

    assert len(seen) == 1 and "labels" not in seen[0]


@pytest.mark.covers("14.6:verify")
def test_the_change_risk_tier_policy_never_reads_labels():
    assert "labels" not in (POLICIES / "change_risk_tier.rego").read_text(encoding="utf-8")
