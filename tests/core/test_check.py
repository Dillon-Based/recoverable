"""`core.check.assess`: the Assessment of a change from a base to a head graph, with Policies faked."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_slos
from recoverable.core.catalog import parse_catalog
from recoverable.core.check import MARKER, NO_CHANGE, POLICY_URL, Assessment, InvalidGraph, assess
from recoverable.core.model.graph import Graph
from recoverable.core.model.slo import SliPoint
from recoverable.core.policy_input import PolicyFinding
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
