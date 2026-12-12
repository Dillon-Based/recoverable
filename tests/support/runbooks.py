"""Reading a generated Runbook's Critical Dependencies section back into data.

Tests use this to compare what a Runbook lists with what the graph says, so an
empty or truncated section fails the comparison instead of skipping a loop.
"""

from __future__ import annotations

import re

DEPENDENCY = re.compile(r"^- `([^`]+)`$", re.MULTILINE)
HEADING = "## Critical Dependencies"


def critical_section(text: str) -> str:
    """The text between the Critical Dependencies heading and the next `## ` heading."""
    after = text[text.index(HEADING) + len(HEADING):]
    end = re.search(r"^## ", after, re.MULTILINE)
    return after[: end.start()] if end else after


def dependency_blocks(section: str) -> dict[str, str]:
    """Each top-level `- `component`` bullet with the lines indented under it."""
    parts = re.split(r"^(?=- `)", section, flags=re.MULTILINE)
    return {DEPENDENCY.match(p.splitlines()[0])[1]: p for p in parts if p.startswith("- `")}


def graph_critical(graph: dict, service: str) -> set[str]:
    """The Components the graph marks as Critical Dependencies of `service`."""
    return {
        d["component"]
        for d in graph["dependencies"]
        if d["business_service"] == service and d["critical"]
    }
