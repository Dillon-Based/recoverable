"""`core.check.build`: the comment text for a base and a head graph."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_slos
from recoverable.core.catalog import parse_catalog
from recoverable.core.check import MARKER, NO_CHANGE, POLICY_URL, build
from recoverable.core.model.graph import Graph
from recoverable.core.model.slo import SliPoint
from tests.builders import component, dependency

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


def _comment(head: Graph = HEAD, records=RECORDS) -> str:
    return build(BASE, head, CATALOG, TEMPLATES, AS_OF, records)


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
    from recoverable.core.policy_input import PolicyFinding

    findings = (
        PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component card-network"),
        PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component other"),
    )
    text = build(BASE, HEAD, CATALOG, TEMPLATES, AS_OF, RECORDS, findings)
    assert text.index("## Concentration Risks") < text.index("## Policy Findings")
    tail = text.split("## Policy Findings\n\n")[1]
    assert tail == (
        "- `third-party-added` (advisory): added Third-Party Component card-network\n"
        "- `third-party-added` (advisory): added Third-Party Component other\n"
    )


@pytest.mark.covers("11.1:verify")
def test_no_findings_leave_the_comment_unchanged():
    assert "Policy Findings" not in build(BASE, HEAD, CATALOG, TEMPLATES, AS_OF, RECORDS)
    assert build(BASE, BASE, CATALOG, TEMPLATES, AS_OF, RECORDS, ()).count("##") == build(
        BASE, BASE, CATALOG, TEMPLATES, AS_OF, RECORDS
    ).count("##")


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
    return build(BASE, head, CATALOG, TEMPLATES, AS_OF, RECORDS, findings, slos=SLOS, points=points)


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
    from recoverable.core.policy_input import PolicyFinding

    findings = (PolicyFinding("third-party-added", "1.0.0", "advisory", "added Third-Party Component other"),)
    text = _budget(_latency(2), head=HEAD, findings=findings)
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
