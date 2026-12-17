"""The GitHub Pages workflow (epic-demo-and-report R1, R3; spine AD-5, AD-10, AD-13).

Static: it reads the YAML as text, like `test_workflows.py`, and runs nothing in CI. The build
test runs the workflow's own build command against the committed inputs.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_workflows import AWS_STEP, _child, _jobs, _steps, _unfold, workflow_violations

NAME = "pages.yml"


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line and not line.lstrip().startswith("#")]


@pytest.fixture
def text(repo_root: Path) -> str:
    return (repo_root / ".github/workflows" / NAME).read_text()


@pytest.mark.p1
@pytest.mark.covers("7.3:verify")
def test_it_runs_on_pushes_to_main_by_hand_and_when_called(text: str) -> None:
    on = _child(_lines(text), "on", 0)

    assert re.findall(r"^\s{2}(\w+):", on, re.MULTILINE) == ["push", "workflow_dispatch", "workflow_call"]
    assert re.search(r"branches:\s*\[main\]", on)


@pytest.mark.p1
@pytest.mark.covers("7.3:verify")
def test_the_token_has_only_contents_read_pages_write_and_id_token_write(text: str) -> None:
    permissions = _child(_lines(text), "permissions", 0)

    assert re.findall(r"^\s+([\w-]+):\s*(\w+)\s*$", permissions, re.MULTILINE) == [
        ("contents", "read"),
        ("pages", "write"),
        ("id-token", "write"),
    ]
    jobs = _jobs(_lines(text))
    assert set(jobs) == {"build", "deploy"}
    assert all(_child(job, "permissions", 4) is None for job in jobs.values())


@pytest.mark.p1
def test_it_uses_no_aws_role_or_secret(text: str, repo_root: Path) -> None:
    lines = _lines(text)

    assert workflow_violations(NAME, text) == []
    assert not AWS_STEP.search(_unfold("\n".join(lines)))
    assert "configure-aws-credentials" not in text
    assert "role-to-assume" not in text
    assert "secrets." not in text and "AWS_" not in text


@pytest.mark.p1
@pytest.mark.covers("7.3:verify")
def test_every_action_is_pinned_to_a_commit_sha(text: str) -> None:
    refs = re.findall(r"^\s*(?:- )?uses:\s*(\S+)", text, re.MULTILINE)

    assert [ref.split("@")[0] for ref in refs] == [
        "actions/checkout",
        "actions/setup-node",
        "astral-sh/setup-uv",
        "actions/configure-pages",
        "actions/upload-pages-artifact",
        "actions/deploy-pages",
    ]
    assert [ref for ref in refs if not re.search(r"@[0-9a-f]{40}$", ref)] == []


@pytest.mark.p1
def test_build_then_deploy_with_the_pages_environment(text: str) -> None:
    jobs = _jobs(_lines(text))

    assert list(jobs) == ["build", "deploy"]
    assert _child(jobs["deploy"], "needs", 4).strip() == "build"
    environment = _child(jobs["deploy"], "environment", 4)
    assert re.search(r"name:\s*github-pages", environment)
    build = "\n".join(_steps(jobs["build"]))
    assert "./scripts/build-pages.sh" in build
    assert re.search(r"actions/upload-pages-artifact@\w+", build) and re.search(r"path:\s*site\b", build)
    assert "persist-credentials: false" in build
    assert re.search(r"ref:\s*main\b", build)  # a call after a push follows the new tip, not the dispatching commit
    assert re.search(r"actions/setup-node@\w+", build) and re.search(r'node-version:\s*"24"', build)
    assert "actions/deploy-pages@" in "\n".join(_steps(jobs["deploy"]))


@pytest.mark.p1
def test_a_deployment_in_progress_is_never_cancelled(text: str) -> None:
    concurrency = _child(_lines(text), "concurrency", 0)

    assert re.search(r"group:\s*pages\s*$", concurrency, re.MULTILINE)
    assert re.search(r"cancel-in-progress:\s*false", concurrency)


@pytest.mark.p1
def test_the_site_is_built_with_the_head_commit_time_as_as_of(repo_root: Path) -> None:
    script = (repo_root / "scripts/build-pages.sh").read_text()

    assert "TZ=UTC" in script and "git show -s --format=%cd" in script and "HEAD" in script
    assert 'recoverable report "${args[@]}" --out "$out/report"' in script
    assert "npm --prefix dashboard ci" in script and "npm --prefix dashboard run build" in script


@pytest.mark.p1
@pytest.mark.skipif(any(shutil.which(tool) is None for tool in ("uv", "git", "npm")), reason="needs uv, git and npm")
@pytest.mark.covers("7.3:verify", "8.1:AC-1", "8.4:AC-2", "8.7:verify")
def test_the_build_command_writes_the_same_site_for_the_same_commit(repo_root: Path, tmp_path: Path) -> None:
    def build(out: Path) -> dict[str, bytes]:
        done = subprocess.run(
            [str(repo_root / "scripts/build-pages.sh"), "--out", str(out)],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr
        return {str(path.relative_to(out)): path.read_bytes() for path in sorted(out.rglob("*")) if path.is_file()}

    first, second = build(tmp_path / "a"), build(tmp_path / "b")
    commit_time = subprocess.run(
        ["git", "show", "-s", "--format=%cd", "--date=format-local:%Y-%m-%dT%H:%M:%SZ", "HEAD"],
        cwd=repo_root,
        env={"TZ": "UTC", "PATH": "/usr/bin:/bin:/usr/local/bin"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    assert first == second
    assert {"index.html", "report/index.html", "data/site-data.json", "report/data/site-data.json"} <= first.keys()
    assert first["data/site-data.json"] == first["report/data/site-data.json"]
    assert commit_time.encode() in first["report/index.html"]
    assert b"./assets/" in first["index.html"] and b"Loading" in first["index.html"]
    assets = re.findall(rb'(?:src|href)="\./(assets/[^"]+)"', first["index.html"])
    assert assets and all(first.get(name.decode()) for name in assets)


@pytest.mark.p1
@pytest.mark.parametrize("target", [".", ".."], ids=["checkout", "parent"])
def test_the_build_refuses_to_empty_the_checkout_or_a_directory_above_it(
    repo_root: Path, tmp_path: Path, target: str
) -> None:
    # The script empties its --out directory, so run a copy: a broken guard then deletes only under tmp_path.
    checkout = tmp_path / "parent" / "checkout"
    script = checkout / "scripts" / "build-pages.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(repo_root / "scripts/build-pages.sh", script)

    # --as-of spares the copy a git repository: without it the script reads the HEAD commit time first.
    done = subprocess.run(
        [str(script), "--out", target, "--as-of", "2026-12-07T12:00:00Z"],
        cwd=checkout,
        capture_output=True,
        text=True,
    )

    assert done.returncode == 1
    assert "refusing to empty" in done.stderr
    assert script.is_file()
