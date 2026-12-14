"""Workflows reach AWS only through OIDC (epic-sample-estate R11): no long-lived
key anywhere, and every AWS step follows a role assumption in its own job.

Reads the YAML as indented text, so it expects block style (`jobs:` at the left
margin, job ids indented two spaces) and fails on a job it cannot read.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

STATIC_KEY = re.compile(
    r"(?i)aws[-_](access[-_]key[-_]id|secret[-_]access[-_]key|session[-_]token)|\b(AKIA|ASIA)[0-9A-Z]{16}\b"
)
AWS_STEP = re.compile(
    r"""uses:\s*["']?aws-actions/"""
    r"|(?<![\w./-])aws\s+[a-z]"
    r"|\bterraform\b[^\n]*\s(plan|apply|destroy|import|refresh)\b"
    r"|\bmake\s+(demo|demo-up|demo-down|test-live|teardown-check)\b"
    r"|\b(demo\.sh|fis_spike\.sh|teardown_check|simulate_iam|boto3)\b"
    r"""|\bRECOVERABLE_LIVE\b|\bpytest\b[^\n]*\s-m[\s=]*["']?live\b"""
)
ASSUME_ROLE = re.compile(r"""uses:\s*["']?aws-actions/configure-aws-credentials@""")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _unfold(text: str) -> str:
    """Put each command on one line: trailing `\\`, and any `run:` value but a `|` block."""
    lines: list[str] = []
    key_column = None
    for line in re.sub(r"\\\n\s*", " ", text).splitlines():
        if key_column is not None and _indent(line) > key_column:
            lines[-1] += " " + line.strip()
            continue
        run = re.match(r"(\s*(?:- )?)run:(?!\s*\|)", line)
        key_column = len(run[1]) if run else None
        lines.append(line)
    return "\n".join(lines)


def _block(lines: list[str], start: int) -> list[str]:
    """The lines nested under `lines[start]`."""
    end = start + 1
    while end < len(lines) and _indent(lines[end]) > _indent(lines[start]):
        end += 1
    return lines[start + 1 : end]


def _child(lines: list[str], key: str, indent: int) -> str | None:
    """`key`'s inline value and nested lines, at exactly `indent`."""
    for index, line in enumerate(lines):
        if _indent(line) == indent and line.strip().startswith(f"{key}:"):
            return "\n".join([line.split(":", 1)[1], *_block(lines, index)])
    return None


def _jobs(lines: list[str]) -> dict[str, list[str]]:
    if "jobs:" not in lines:
        return {}
    body = _block(lines, lines.index("jobs:"))
    return {line.strip().rstrip(":"): _block(body, index) for index, line in enumerate(body) if _indent(line) == 2}


def _steps(job: list[str]) -> list[str]:
    for index, line in enumerate(job):
        if line.strip() == "steps:":
            body = _block(job, index)
            if not body:
                # `- ` items may sit at the same indent as `steps:`.
                body = job[index + 1 :]
            starts = [
                i for i, item in enumerate(body) if item.lstrip().startswith("- ") and _indent(item) == _indent(body[0])
            ]
            return ["\n".join(body[a:b]) for a, b in zip(starts, [*starts[1:], len(body)], strict=True)]
    return []


def workflow_violations(name: str, text: str) -> list[str]:
    lines = [re.sub(r"(^|\s)#.*$", "", line).rstrip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    found = []
    if STATIC_KEY.search("\n".join(lines)):
        found.append(f"{name}: long-lived AWS key")
    jobs = _jobs(lines)
    if not jobs:
        found.append(f"{name}: no readable jobs")
    top_permissions = _child(lines, "permissions", 0) or ""
    for job_id, job in jobs.items():
        steps = _steps(job)
        if not steps and _child(job, "uses", 4) is None:
            found.append(f"{name}: job {job_id}: no readable steps")
        # A job's own permissions replace the workflow's.
        own = _child(job, "permissions", 4)
        permissions = top_permissions if own is None else own
        assumed = False
        for number, step in enumerate(steps, start=1):
            problem, assumed = _step_violation(step, permissions, assumed)
            if problem:
                found.append(f"{name}: job {job_id}, step {number}: {problem}")
    return found


def _step_violation(step: str, permissions: str, assumed: bool) -> tuple[str | None, bool]:
    """What is wrong with one step, if anything, and whether a role is assumed after it."""
    if not ASSUME_ROLE.search(step):
        if AWS_STEP.search(_unfold(step)) and not assumed:
            return "AWS step without an OIDC role", assumed
        return None, assumed
    if "role-to-assume:" not in step:
        return "AWS credentials without role-to-assume", assumed
    if not re.search(r"id-token:\s*write", permissions):
        return "assumes a role without id-token: write", assumed
    return None, True


def _workflows(repo_root: Path) -> list[Path]:
    return sorted((repo_root / ".github/workflows").glob("*.y*ml"))


@pytest.mark.p1
@pytest.mark.covers("1.1:AC-4", "1.5:AC-1", "5.7:AC-2")
def test_workflows_reach_aws_only_through_oidc(repo_root: Path) -> None:
    paths = _workflows(repo_root)
    assert {"aws-oidc.yml", "test.yml"} <= {p.name for p in paths}

    assert [v for p in paths for v in workflow_violations(p.name, p.read_text())] == []


@pytest.mark.p1
@pytest.mark.covers("1.1:AC-4", "1.13:AC-3")
def test_pr_gate_has_no_aws_access(repo_root: Path) -> None:
    text = (repo_root / ".github/workflows/test.yml").read_text()
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]

    assert not AWS_STEP.search(_unfold("\n".join(lines)))
    assert "id-token" not in text


@pytest.mark.p1
@pytest.mark.covers("1.5:AC-4")
def test_oidc_workflow_is_manual_and_only_prints_the_identity(repo_root: Path) -> None:
    text = (repo_root / ".github/workflows/aws-oidc.yml").read_text()
    lines = [line for line in text.splitlines() if line and not line.lstrip().startswith("#")]

    assert _child(lines, "on", 0).split() == ["workflow_dispatch:"]
    assert list(_jobs(lines)) == ["identity"]
    job = _jobs(lines)["identity"]
    assert _child(job, "environment", 4).strip() == "experiments"
    assert re.search(r"role-to-assume:\s*\$\{\{\s*vars\.AWS_EXPERIMENT_ROLE_ARN\s*\}\}", text)
    assert re.findall(r"^\s*(?:- )?run:\s*(.*)$", text, re.MULTILINE) == ["aws sts get-caller-identity"]


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-2")
def test_every_action_is_pinned_to_a_commit(repo_root: Path) -> None:
    """A reusable workflow of this repository is called by path, so it runs at the caller's commit."""
    unpinned = [
        f"{path.name}: {ref}"
        for path in _workflows(repo_root)
        for ref in re.findall(r"^\s*(?:- )?uses:\s*(\S+)", path.read_text(), re.MULTILINE)
        if not re.search(r"@[0-9a-f]{40}$", ref) and not ref.startswith("./.github/workflows/")
    ]

    assert unpinned == []


ASSUME = """\
      - uses: aws-actions/configure-aws-credentials@dc15517bef6b1d2dbba9c6871a971c61ecfbc08e
        with:
          role-to-assume: ${{ vars.ROLE }}
"""
CALL = "      - run: aws sts get-caller-identity\n"


def _workflow(steps: str, permissions: str = "      id-token: write\n") -> str:
    return f"on: push\njobs:\n  one:\n    runs-on: ubuntu-latest\n    permissions:\n{permissions}    steps:\n{steps}"


@pytest.mark.p1
def test_workflow_check_accepts_the_oidc_shape() -> None:
    assert workflow_violations("ok.yml", _workflow(ASSUME + CALL)) == []


@pytest.mark.p1
@pytest.mark.parametrize(
    "text",
    [
        _workflow(ASSUME + "          aws-access-key-id: ${{ secrets.KEY }}\n" + CALL),
        _workflow(CALL) + "        env:\n          AWS_SECRET_ACCESS_KEY: ${{ secrets.KEY }}\n",
        _workflow(CALL),
        _workflow("      - run: |\n          make demo-up\n"),
        _workflow("      - run: terraform -chdir=infra/estate apply\n"),
        _workflow("      - run: >-\n          terraform -chdir=infra/estate\n          apply\n"),
        _workflow("      - run: |\n          terraform -chdir=infra/estate \\\n            apply\n"),
        _workflow("      - run: RECOVERABLE_LIVE=1 uv run pytest -m live\n"),
        _workflow('      - uses: "aws-actions/amazon-ecr-login@v2"\n'),
        _workflow(CALL + ASSUME),
        _workflow(ASSUME + CALL, permissions="      contents: read\n"),
        _workflow(ASSUME.replace("role-to-assume", "role-session-name") + CALL),
        _workflow(ASSUME + CALL) + "  two:\n    runs-on: ubuntu-latest\n    steps:\n" + CALL,
        "on: push\njobs:\n  one: {runs-on: ubuntu-latest, steps: [{run: aws s3 ls}]}\n",
    ],
    ids=[
        "key input",
        "key env",
        "no role",
        "make target",
        "terraform apply",
        "folded terraform",
        "continued terraform",
        "live tests",
        "quoted action",
        "role too late",
        "no id-token",
        "no role-to-assume",
        "role in another job",
        "unreadable job",
    ],
)
def test_workflow_check_rejects_planted_failures_naming_the_file(text: str) -> None:
    found = workflow_violations("planted.yml", text)

    assert found and all(v.startswith("planted.yml:") for v in found)
