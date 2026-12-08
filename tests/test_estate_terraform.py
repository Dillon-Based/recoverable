"""Static checks on infra/estate: the planted payments-svc -> postgres coupling
stays hidden (story 2 acceptance criterion 3)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

POSTGRES_REFERENCES = ("aws_db_instance.postgres", "aws_security_group.postgres", "aws_ssm_parameter.database_url")


def _blocks(text: str) -> dict[str, str]:
    """Top-level `resource`/`data` blocks keyed by `type.name`, plus each `locals` entry."""
    blocks: dict[str, str] = {}
    for match in re.finditer(r'^(resource|data|locals)\b([^{\n]*)\{', text, re.MULTILINE):
        depth, end = 0, match.end() - 1
        for end in range(match.end() - 1, len(text)):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            if depth == 0:
                break
        body = text[match.end():end]
        if match.group(1) == "locals":
            for entry in re.finditer(r"^  (\w+)\s*=", body, re.MULTILINE):
                rest = body[entry.start():]
                nxt = re.search(r"^  \w+\s*=", rest[1:], re.MULTILINE)
                blocks[f"local.{entry.group(1)}"] = rest[: nxt.start() + 1 if nxt else None]
        else:
            labels = re.findall(r'"([^"]+)"', match.group(2))
            prefix = "data." if match.group(1) == "data" else ""
            blocks[prefix + ".".join(labels)] = body
    return blocks


def _closure(blocks: dict[str, str], roots: list[str]) -> set[str]:
    """Every block reachable from roots by Terraform references."""
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        name = stack.pop()
        if name in seen or name not in blocks:
            continue
        seen.add(name)
        stack.extend(other for other in blocks if other not in seen and re.search(
            rf"\b{re.escape(other)}\b", blocks[name]))
    return seen


@pytest.mark.p1
def test_no_payments_svc_resource_references_postgres(repo_root: Path) -> None:
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra" / "estate").glob("*.tf")))
    blocks = _blocks(text)
    roots = [name for name in blocks if "payments_svc" in name]
    assert "aws_ecs_task_definition.payments_svc" in roots

    reachable = _closure(blocks, roots)

    leaks = sorted(name for name in reachable for ref in POSTGRES_REFERENCES if ref in blocks[name])
    assert leaks == []
    assert not any(name in reachable for name in POSTGRES_REFERENCES)


@pytest.mark.p1
def test_ledger_svc_does_reference_postgres_by_terraform(repo_root: Path) -> None:
    """Control: the declared path is wired by reference, so the check above can fail."""
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra" / "estate").glob("*.tf")))
    blocks = _blocks(text)

    reachable = _closure(blocks, ["aws_ecs_task_definition.ledger_svc"])

    assert "aws_ssm_parameter.database_url" in reachable
    assert "aws_db_instance.postgres" in reachable
