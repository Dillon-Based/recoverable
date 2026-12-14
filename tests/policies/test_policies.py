"""The shipped Policies judging real changes: `core.check.assess` with the Conftest adapter, in-process.

Each case runs the real Rego through `ConftestEvaluator`; no CLI process is started. The command's own
contract (paths, exit codes, posting, `--policies`) stays in tests/cli/.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.conftest import ConftestEvaluator
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.terraform import planned_resources
from recoverable.core.catalog import CatalogInvalid, parse_catalog
from recoverable.core.check import Assessment, assess
from recoverable.core.model.catalog import Catalog
from recoverable.core.model.graph import Graph
from tests.builders import component, dependency
from tests.support import plans
from tests.support.policies import POLICIES, promoted_policies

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


@pytest.mark.covers("11.6:verify")
def test_every_shipped_policy_declares_advisory():
    policies = sorted(
        rego for rego in POLICIES.glob("*.rego") if not rego.name.endswith("_test.rego") and rego.name != "lib.rego"
    )
    # A new Policy joins this list, so the check below can never pass by finding nothing.
    assert [rego.stem for rego in policies] == ["catalog", "concentration", "coverage", "demo_tag", "third_party_added"]
    for rego in policies:
        text = rego.read_text(encoding="utf-8")
        assert 'severity := "advisory"' in text and "gating" not in text, rego.name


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
