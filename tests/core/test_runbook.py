"""`core.runbook.render`: Critical Dependencies, Impact Tolerance, determinism."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from recoverable.core.model.graph import Graph
from recoverable.core.runbook import MissingDependencies, render

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 8, tzinfo=UTC)
TEMPLATES = {
    str(path.relative_to(ROOT / "templates/runbook")): path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "templates/runbook").rglob("*.j2"))
}
CATALOG = yaml.safe_load((ROOT / "services.yaml").read_text(encoding="utf-8"))

pytestmark = pytest.mark.p1


def _graph(**changes) -> Graph:
    data = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
    data.update(changes)
    return Graph.model_validate_json(json.dumps(data))


def _listed(text: str) -> list[str]:
    return [line[3:-1] for line in text.splitlines() if line.startswith("- `")]


def test_fixture_graph_lists_critical_dependencies_in_id_order_with_tolerance():
    runbooks = render(_graph(), CATALOG, TEMPLATES, AS_OF)
    assert set(runbooks) == {"make-a-payment", "view-balance"}
    assert _listed(runbooks["make-a-payment"]) == sorted(_listed(runbooks["make-a-payment"]))
    assert len(_listed(runbooks["make-a-payment"])) == 6
    assert len(_listed(runbooks["view-balance"])) == 3
    for text in runbooks.values():
        assert "180 seconds (scaled for the demo)" in text
        assert "As of: 2026-12-08T00:00:00Z" in text


def test_non_critical_dependency_is_omitted():
    graph = _graph()
    rows = [d.model_dump(mode="json", by_alias=True) for d in graph.dependencies]
    for row in rows:
        if row["business_service"] == "make-a-payment" and row["component"] == "redis":
            row.update(critical=False, noncritical_reason="cache only")
    text = render(_graph(dependencies=rows), CATALOG, TEMPLATES, AS_OF)["make-a-payment"]
    assert "redis" not in _listed(text)
    assert len(_listed(text)) == 5


def test_none_critical_says_so():
    rows = [
        {**d.model_dump(mode="json", by_alias=True), "critical": False, "noncritical_reason": "optional"}
        for d in _graph().dependencies
    ]
    text = render(_graph(dependencies=rows), CATALOG, TEMPLATES, AS_OF)["view-balance"]
    assert _listed(text) == []
    assert "no Critical Dependencies" in text


def test_renders_are_equal():
    assert render(_graph(), CATALOG, TEMPLATES, AS_OF) == render(_graph(), CATALOG, TEMPLATES, AS_OF)


def test_catalog_service_without_dependencies_raises():
    rows = [d.model_dump(mode="json", by_alias=True) for d in _graph().dependencies if d.business_service != "view-balance"]
    with pytest.raises(MissingDependencies, match="view-balance"):
        render(_graph(dependencies=rows), CATALOG, TEMPLATES, AS_OF)


def _record(repo_root, case):
    from recoverable.adapters.ledger_store import load_records

    return load_records(repo_root / "tests/fixtures/ledgers" / case)


def test_without_records_every_dependency_is_untested_with_zero_coverage():
    runbooks = render(_graph(), CATALOG, TEMPLATES, AS_OF)
    assert runbooks["make-a-payment"].count("Dependency Status: Untested") == 6
    assert "0/6 Critical Dependencies are Passing." in runbooks["make-a-payment"]
    assert "0/3 Critical Dependencies are Passing." in runbooks["view-balance"]
    assert "Latest Result" not in runbooks["view-balance"]


def test_failed_result_shows_its_date_duration_and_record_id(repo_root):
    records = _record(repo_root, "one-failed-result")
    as_of = datetime(2026, 12, 7, 12, tzinfo=UTC)
    runbooks = render(_graph(), CATALOG, TEMPLATES, as_of, records)
    payment = runbooks["make-a-payment"].splitlines()
    i = payment.index("- `postgres`")
    assert payment[i + 1] == "  - Dependency Status: Failing"
    assert payment[i + 2] == (
        "  - Latest Result: 2026-12-06, Disruption Duration 190.0 s, record `01M95KKAG0F1XT0RE00000000B`"
    )
    assert "  - Dependency Status: Passing" in runbooks["view-balance"]
    assert "1/3 Critical Dependencies are Passing." in runbooks["view-balance"]
    assert render(_graph(), CATALOG, TEMPLATES, as_of, records) == runbooks


def _recovery_of(text: str, component: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index(f"- `{component}`")
    block = lines[start + 1 :]
    end = next((i for i, line in enumerate(block) if line.startswith("- ") or line.startswith("#")), len(block))
    block = block[:end]
    return block[block.index("  - Recovery steps:") + 1 :]


def test_every_critical_dependency_has_its_own_recovery_steps():
    runbooks = render(_graph(), CATALOG, TEMPLATES, AS_OF)
    for text in runbooks.values():
        for component in _listed(text):
            steps = _recovery_of(text, component)
            assert steps and all(line.startswith("    ") for line in steps)
            assert "No recovery steps are written" not in "\n".join(steps)
    assert any("pending_authorization" in line for line in _recovery_of(runbooks["make-a-payment"], "card-network"))
    assert any("Multi-AZ" in line for line in _recovery_of(runbooks["view-balance"], "postgres"))


def test_unknown_component_gets_the_generic_recovery_steps():
    graph = _graph()
    rows = [d.model_dump(mode="json", by_alias=True) for d in graph.dependencies]
    rows.append({"business_service": "view-balance", "component": "config-svc", "critical": True, "noncritical_reason": None})
    components = [c.model_dump(mode="json", by_alias=True) for c in graph.components]
    components.append({"id": "config-svc", "entry_point": False, "third_party": False})
    text = render(_graph(dependencies=rows, components=components), CATALOG, TEMPLATES, AS_OF)["view-balance"]
    assert "No recovery steps are written for `config-svc` yet." in "\n".join(_recovery_of(text, "config-svc"))
    assert "No recovery steps are written" not in "\n".join(_recovery_of(text, "postgres"))
