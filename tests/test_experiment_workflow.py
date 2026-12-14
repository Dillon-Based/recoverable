"""The manually triggered Experiment workflow (epic-experiments R1, R4; spine AD-12, AD-13).

Static: it reads the YAML as text, like `test_workflows.py`, and runs nothing. A planted
change to the trigger, the environment, the concurrency group or the guard-before-push
order must fail here, because no CI run exercises this workflow.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_workflows import _child, _jobs, _steps, workflow_violations

NAME = "experiment.yml"


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line and not line.lstrip().startswith("#")]


def _job(text: str) -> list[str]:
    jobs = _jobs(_lines(text))
    assert list(jobs) == ["experiment", "pages"]
    return jobs["experiment"]


def _runs(step: str) -> str:
    """The shell of a step: its `run:` value and the block under it."""
    match = re.search(r"^[ -]*run:(.*(?:\n(?:[ ]{10,}.*|))*)", step, re.MULTILINE)
    return match[1] if match else ""


@pytest.fixture
def text(repo_root: Path) -> str:
    return (repo_root / ".github/workflows" / NAME).read_text()


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-1")
def test_the_only_trigger_is_manual(text: str) -> None:
    on = _child(_lines(text), "on", 0)

    assert re.findall(r"^\s{2}(\w+):", on, re.MULTILINE) == ["workflow_dispatch"]


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-1")
def test_it_runs_in_the_experiments_environment_with_the_experiment_role(text: str) -> None:
    job = _job(text)

    assert (_child(job, "environment", 4) or "").strip() == "experiments"
    assert re.search(r"role-to-assume:\s*\$\{\{\s*vars\.AWS_EXPERIMENT_ROLE_ARN\s*\}\}", text)
    assert _child(_lines(text), "permissions", 0).strip() == "{}"
    own = _child(job, "permissions", 4)
    assert re.search(r"id-token:\s*write", own) and re.search(r"contents:\s*write", own)


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-1")
def test_writers_share_one_concurrency_group_and_never_cancel(text: str) -> None:
    concurrency = _child(_job(text), "concurrency", 4)

    assert re.search(r"group:\s*repo-writer\s*$", concurrency, re.MULTILINE)
    assert re.search(r"cancel-in-progress:\s*false", concurrency)


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-1")
def test_the_guard_runs_before_the_push_and_before_every_push_attempt(text: str) -> None:
    steps = _steps(_job(text))
    guard = next(i for i, s in enumerate(steps) if "ledger-guard" in _runs(s))
    push = next(i for i, s in enumerate(steps) if "git push" in _runs(s))
    experiment = next(i for i, s in enumerate(steps) if "recoverable experiment" in _runs(s))
    shell = _runs(steps[push])

    assert experiment < guard < push
    assert shell.index("ledger-guard") < shell.index("git push")
    assert "for attempt in" in shell and "git rebase" in shell and "git rebase --abort" in shell


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-3")
def test_it_stages_only_the_ledger_and_the_runbooks_and_never_forces(text: str) -> None:
    shell = "\n".join(_runs(s) for s in _steps(_job(text)))

    assert re.findall(r"git add (.*)", shell) == ["evidence/ledger runbooks"]
    assert not re.search(r"--force|--force-with-lease|push\s+(-\w*f|\+)", shell)
    assert "git push origin HEAD:main" in shell


@pytest.mark.p1
def test_inputs_reach_the_shell_only_through_env(text: str) -> None:
    steps = _steps(_job(text))

    assert [s for s in steps if "${{" in _runs(s)] == []
    assert any("COMPONENT: ${{ inputs.component }}" in s for s in steps)
    check = next(s for s in steps if "must be lowercase" in s)
    assert "[a-z0-9-]+" in check and check.index("exit 1") < text.index("configure-aws-credentials")


@pytest.mark.p1
def test_a_failed_run_still_pushes_its_record_and_then_fails_the_job(text: str) -> None:
    steps = _steps(_job(text))
    run = next(s for s in steps if "recoverable experiment" in _runs(s))

    assert "|| rc=$?" in run and 'echo "rc=$rc" >> "$GITHUB_OUTPUT"' in run
    assert "steps.run.outputs.rc" in steps[-1] and 'exit "$RC"' in steps[-1]
    assert "git diff --cached --quiet" in text


@pytest.mark.p1
@pytest.mark.covers("5.7:AC-2")
def test_it_passes_the_oidc_and_pinning_checks(text: str) -> None:
    assert workflow_violations(NAME, text) == []
    assert [
        r
        for r in re.findall(r"^\s*(?:- )?uses:\s*(\S+)", text, re.MULTILINE)
        if not re.search(r"@[0-9a-f]{40}$", r) and r != "./.github/workflows/pages.yml"
    ] == []


@pytest.mark.p1
def test_pages_is_called_after_the_push_whatever_the_experiment_exit_code(text: str) -> None:
    """A push made with GITHUB_TOKEN starts no workflow (AD-13), so this one calls Pages itself."""
    jobs = _jobs(_lines(text))
    pages = jobs["pages"]

    assert _child(pages, "uses", 4).strip() == "./.github/workflows/pages.yml"
    assert _child(pages, "needs", 4).strip() == "experiment"
    condition = _child(pages, "if", 4)
    assert "always()" in condition and "needs.experiment.outputs.pushed == 'true'" in condition
    assert _child(pages, "steps", 4) is None
    assert re.findall(r"^\s+([\w-]+):\s*(\w+)\s*$", _child(pages, "permissions", 4), re.MULTILINE) == [
        ("contents", "read"),
        ("pages", "write"),
        ("id-token", "write"),
    ]
    push = next(s for s in _steps(jobs["experiment"]) if "git push" in _runs(s))
    assert "id: push" in push and 'echo "pushed=true" >> "$GITHUB_OUTPUT"' in _runs(push)
    assert re.search(
        r"pushed:\s*\$\{\{\s*steps\.push\.outputs\.pushed\s*\}\}", _child(jobs["experiment"], "outputs", 4)
    )


def _swap_steps(text: str, first: str, second: str) -> str:
    """Move the step named `first` after the step named `second` (adjacent steps)."""
    a, b = text.index(f"      - name: {first}\n"), text.index(f"      - name: {second}\n")
    end = text.index("\n      - name:", b + 1)
    return text[:a] + text[b:end] + "\n\n" + text[a:b].rstrip("\n") + text[end:]


# One planted change per property the Experiment workflow is meant to pin. Each must make the
# matching static test fail, so a test that quietly stopped checking would be caught here.
MUTATIONS = [
    pytest.param(
        test_the_only_trigger_is_manual,
        lambda t: t.replace("on:\n  workflow_dispatch:", "on:\n  push:\n  workflow_dispatch:"),
        id="trigger-adds-push",
    ),
    pytest.param(
        test_the_only_trigger_is_manual,
        lambda t: t.replace("on:\n  workflow_dispatch:", "on:\n  schedule:"),
        id="trigger-becomes-schedule",
    ),
    pytest.param(
        test_it_runs_in_the_experiments_environment_with_the_experiment_role,
        lambda t: t.replace("environment: experiments", "environment: staging"),
        id="environment-changes",
    ),
    pytest.param(
        test_it_runs_in_the_experiments_environment_with_the_experiment_role,
        lambda t: t.replace("    environment: experiments\n", ""),
        id="environment-removed",
    ),
    pytest.param(
        test_writers_share_one_concurrency_group_and_never_cancel,
        lambda t: t.replace("group: repo-writer", "group: experiment-${{ github.ref }}"),
        id="concurrency-group-changes",
    ),
    pytest.param(
        test_writers_share_one_concurrency_group_and_never_cancel,
        lambda t: t.replace("cancel-in-progress: false", "cancel-in-progress: true"),
        id="concurrency-cancels",
    ),
    pytest.param(
        test_the_guard_runs_before_the_push_and_before_every_push_attempt,
        lambda t: _swap_steps(t, "Ledger guard", "Commit and push"),
        id="guard-step-after-push-step",
    ),
    pytest.param(
        test_the_guard_runs_before_the_push_and_before_every_push_attempt,
        lambda t: t.replace(
            "            uv run recoverable ledger-guard --base origin/main\n            if git push",
            "            if git push",
        ),
        id="no-guard-before-each-push-attempt",
    ),
]


@pytest.mark.p1
@pytest.mark.parametrize(("check", "plant"), MUTATIONS)
def test_a_planted_change_fails_the_static_check(check, plant, text: str) -> None:
    """Story 5.7 AC-1: the static test fails if the trigger, environment, concurrency group
    or guard-before-push order is changed."""
    check(text)  # the real workflow passes
    planted = plant(text)
    assert planted != text, "the planted change did not apply, so this case proves nothing"

    with pytest.raises((AssertionError, ValueError)):  # `.index` raises ValueError when the guard is gone
        check(planted)
