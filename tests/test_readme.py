"""The README's opening section and links (epic-demo-and-report R3, story 7.5)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)


def _prose(text: str) -> str:
    return FENCE.sub("", text)


@pytest.fixture
def readme(repo_root: Path) -> str:
    return (repo_root / "README.md").read_text()


@pytest.fixture
def opening(readme: str) -> str:
    return readme[: readme.index("\n## ")]


@pytest.mark.p1
@pytest.mark.covers("4.5:verify", "7.5:verify", "7.7:verify")
def test_every_relative_link_resolves_to_a_committed_file(readme: str, repo_root: Path) -> None:
    targets = [t for t in LINK.findall(_prose(readme)) if not re.match(r"[a-z][a-z0-9+.-]*:", t)]
    assert targets
    missing = [t for t in targets if not (repo_root / t.split("#")[0]).is_file()]
    assert missing == []


@pytest.mark.p1
@pytest.mark.covers("7.5:verify", "7.7:verify")
def test_opening_states_the_ai_assisted_build(opening: str) -> None:
    assert "AI-assisted" in opening
    assert "Claude Code" in opening
    assert "BMad" in opening


@pytest.mark.p1
@pytest.mark.covers("7.5:verify")
def test_opening_links_report_sample_runbook_and_control_map(opening: str) -> None:
    links = LINK.findall(opening)
    assert any(t.startswith("https://") and t.endswith("/recoverable/") for t in links)
    assert any(t.startswith("runbooks/") and t.endswith(".md") for t in links)
    assert any(t.startswith("controls/") and t.endswith(".yaml") for t in links)


@pytest.mark.p1
def test_opening_has_the_loop_diagram(opening: str) -> None:
    match = re.search(r"^```mermaid\n(.*?)^```", opening, re.DOTALL | re.MULTILINE)
    assert match
    for step in ("Discover", "Runbook", "Experiment", "Evidence", "PR check"):
        assert step in match.group(1)


@pytest.mark.p1
@pytest.mark.covers("10.4:verify")
def test_graph_database_section_has_the_commands_and_the_neptune_paragraph(readme: str) -> None:
    section = readme[readme.index("\n## Graph database\n") :]
    for command in ("make graphdb-up", "uv run recoverable graphdb load", "make test-graphdb"):
        assert command in section
    neptune = next(p for p in section.split("\n\n") if p.startswith("**Amazon Neptune.**"))
    assert "openCypher" in neptune
    assert "Neptune is not built" in neptune
