"""The committed Runbooks match the committed graph (story 4.5).

`runbooks/<service>.md` is generated from `state/graph.json`. Nothing else stops one being
regenerated without the other, so each Runbook must exist, name its Business Service, list
exactly the Critical Dependencies the graph gives that service, and give recovery steps for
each. Whether an operator has read the steps is a human check and is not asserted here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.support.runbooks import DEPENDENCY, critical_section, dependency_blocks, graph_critical

pytestmark = pytest.mark.p1

SERVICES = ("make-a-payment", "view-balance")


@pytest.fixture
def committed_graph(repo_root: Path) -> dict:
    """`state/graph.json` as committed: the graph the Runbooks are generated from."""
    return json.loads((repo_root / "state/graph.json").read_text())


def test_the_graph_has_exactly_the_expected_business_services(committed_graph: dict) -> None:
    assert {d["business_service"] for d in committed_graph["dependencies"]} == set(SERVICES)


@pytest.mark.parametrize("service", SERVICES)
def test_the_runbook_exists_and_names_its_business_service(repo_root: Path, service: str) -> None:
    path = repo_root / "runbooks" / f"{service}.md"

    assert path.is_file()
    assert f"- Business Service: `{service}`" in path.read_text()


@pytest.mark.parametrize("service", SERVICES)
def test_the_runbook_lists_the_graphs_critical_dependencies(
    repo_root: Path, committed_graph: dict, service: str
) -> None:
    text = (repo_root / "runbooks" / f"{service}.md").read_text()
    listed = dependency_blocks(critical_section(text))
    expected = graph_critical(committed_graph, service)

    assert expected, "the graph gives this service no Critical Dependency, so the comparison would prove nothing"
    assert set(listed) == expected
    assert len(listed) == len(DEPENDENCY.findall(critical_section(text)))  # none listed twice
    assert f"/{len(expected)} Critical Dependencies are Passing" in text  # Coverage counts the same set


@pytest.mark.parametrize("service", SERVICES)
def test_every_critical_dependency_has_recovery_steps(repo_root: Path, committed_graph: dict, service: str) -> None:
    text = (repo_root / "runbooks" / f"{service}.md").read_text()
    blocks = dependency_blocks(critical_section(text))

    assert blocks, "no Critical Dependency is listed, so there would be no recovery steps to check"
    assert set(blocks) == graph_critical(committed_graph, service)
    for component, block in blocks.items():
        assert "Recovery steps:" in block, component
        assert re.search(r"^\s+1\. \S", block, re.MULTILINE), component


def test_a_dependency_missing_from_a_runbook_is_detected(repo_root: Path, committed_graph: dict) -> None:
    """The comparison can fail: dropping one Dependency's block makes the sets differ."""
    text = (repo_root / "runbooks/make-a-payment.md").read_text()
    blocks = dependency_blocks(critical_section(text))
    del blocks["redis"]

    assert set(blocks) != graph_critical(committed_graph, "make-a-payment")
