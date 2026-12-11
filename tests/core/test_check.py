"""`core.check.build`: the comment text for a base and a head graph."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.core.check import MARKER, NO_CHANGE, build
from recoverable.core.model.graph import Graph

ROOT = Path(__file__).resolve().parents[2]
AS_OF = datetime(2026, 12, 7, 12, tzinfo=UTC)
TEMPLATES = {
    str(path.relative_to(ROOT / "templates/runbook")): path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "templates/runbook").rglob("*.j2"))
}
CATALOG = yaml.safe_load((ROOT / "tests/fixtures/services-180.yaml").read_text(encoding="utf-8"))
RECORDS = load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed")

pytestmark = pytest.mark.p1


def _graph(extra: tuple[str, ...] = ()) -> Graph:
    data = json.loads((ROOT / "tests/fixtures/discovery/graph.json").read_text(encoding="utf-8"))
    if extra:
        data["components"].append({"id": "config-svc", "third_party": False, "entry_point": False})
    for service in extra:
        data["dependencies"].append(
            {"business_service": service, "component": "config-svc", "critical": True, "noncritical_reason": None}
        )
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
    for component in ("api", "postgres", "ledger-svc"):
        assert f"`{component}`:" not in risks


def test_output_is_deterministic():
    assert _comment() == _comment(records=list(reversed(RECORDS)))
