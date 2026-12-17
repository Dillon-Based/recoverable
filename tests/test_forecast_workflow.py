"""Exercise both jobs on a full scratch clone, with no AWS or GitHub calls."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import mint_ulid
from scripts import forecast_workflow as workflow
from tests.builders import forecast_file

pytestmark = pytest.mark.p1


def test_wiring(repo_root):
    directory = repo_root / ".github/workflows"
    text = (directory / "forecast.yml").read_text()
    config = yaml.safe_load(text)
    assert config[True] == {"push": {"branches": ["main"]}, "workflow_dispatch": None}
    assert config["permissions"] == {}
    jobs = config["jobs"]
    compute, publish, pages = (jobs[name] for name in ("compute", "publish", "pages"))
    assert compute["if"] == "github.ref == 'refs/heads/main'"
    assert compute["permissions"] == {
        "contents": "read",
        "actions": "read",
        "pull-requests": "read",
        "id-token": "write",
    }
    assert publish["permissions"] == {"contents": "write"}
    assert "concurrency" not in compute and "concurrency" not in config
    assert publish["concurrency"] == {"group": "repo-writer", "cancel-in-progress": False}
    for job in (compute, publish):
        assert "environment" not in job
        assert job["steps"][0]["with"] == {"ref": "main", "fetch-depth": 0}
    assert jobs["planning-failures"]["if"] == "needs.compute.outputs.failed > 0"
    assert "exit 1" in jobs["planning-failures"]["steps"][0]["run"]
    assert publish["if"] == "needs.compute.outputs.count > 0"
    assert compute["steps"][-1]["with"]["path"] == "${{ runner.temp }}/candidates/*.jsonl"
    download = publish["steps"][-2]["with"]
    assert download["artifact-ids"] == "${{ needs.compute.outputs.artifact }}"
    assert download["path"] == "${{ runner.temp }}/candidates"
    assert publish["outputs"] == {"pushed": "${{ steps.push.outputs.pushed }}"}
    [push] = [step for step in publish["steps"] if step.get("id") == "push"]
    assert "forecast_workflow.py publish" in push["run"]
    assert pages["if"] == "${{ always() && needs.publish.outputs.pushed == 'true' }}"
    assert pages["uses"] == "./.github/workflows/pages.yml"
    assert pages["permissions"] == {"pages": "write", "contents": "read", "id-token": "write"}
    assert "role-to-assume: ${{ vars.AWS_FORECAST_ROLE_ARN }}" in text
    assert sum(p.read_text().count("AWS_FORECAST_ROLE_ARN") for p in directory.glob("*.y*ml")) == 1


PUSH_ATTEMPTS = 5  # the publisher's retry limit


@pytest.fixture
def batch(tmp_path, monkeypatch, repo_root):
    for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        monkeypatch.setenv(name, str(tmp_path / name))
    for name in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(name, "tester")
        monkeypatch.setenv(name.replace("NAME", "EMAIL"), "tester@example.com")
    monkeypatch.chdir(tmp_path)
    git = workflow.git
    git("init", "--bare", "-b", "main", "origin")
    git("clone", "origin", "local")
    monkeypatch.chdir(tmp_path / "local")
    git("commit", "--allow-empty", "-m", "root")
    path = Path(workflow.FORECAST_WORKFLOW)
    path.parent.mkdir(parents=True)
    path.touch()
    git("add", ".")
    files = tmp_path / "candidates"
    files.mkdir()
    template = forecast_file(repo_root)
    shas = []
    for i in range(3):
        git("commit", "--allow-empty", "-m", str(i))
        sha = git("rev-parse", "HEAD")
        shas.append(sha)
        data = json.loads(template.read_bytes())
        data["record_id"] = mint_ulid()
        data["body"].update(
            merge_commit=sha,
            base_commit=git("rev-parse", "HEAD^1"),
            as_of=workflow.timestamp(sha).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        (files / f"{sha}.jsonl").write_text(json.dumps(data))
    git("push", "origin", "main")
    return files, shas


@pytest.mark.parametrize("failure", ["middle", "all", "skip", "api", "pending"])
def test_compute(batch, monkeypatch, failure):
    files, shas = batch
    out = files.parent / "computed"
    attempted = []
    original = subprocess.run

    def run(cmd, **kwargs):
        if cmd == ["recoverable", "forecast", "pending"]:
            if failure == "pending":
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(shas))
        if cmd[0] == "scripts/plan-change.sh":
            _, base, head, _plans = cmd
            sha = workflow.git("-C", str(head), "rev-parse", "HEAD")
            attempted.append(sha)
            assert workflow.git("-C", str(base), "rev-parse", "HEAD") == workflow.git("rev-parse", sha + "^1")
            return subprocess.CompletedProcess(cmd, int(failure == "all" or (failure == "middle" and sha == shas[1])))
        if cmd[:2] == ["recoverable", "forecast"]:
            if failure == "api":
                raise subprocess.CalledProcessError(1, cmd)
            args = dict(zip(cmd[2::2], cmd[3::2], strict=True))
            sha = attempted[-1]
            assert args["--merge-commit"] == sha
            assert args["--as-of"] == workflow.timestamp(sha).strftime("%Y-%m-%dT%H:%M:%SZ")
            root = args["--base"].parent
            assert args["--catalog"] == root / "head/services.yaml"
            for side in ("base", "head"):
                assert args[f"--{side}-plan"] == root / f"plans/{side}.json"
            if failure != "skip":
                ledger = args["--ledger-out"]
                ledger.mkdir()
                (ledger / "record.jsonl").write_bytes((files / f"{sha}.jsonl").read_bytes())
            return subprocess.CompletedProcess(cmd, 0)
        return original(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    if failure in ("api", "pending"):
        with pytest.raises(subprocess.CalledProcessError):
            workflow.compute(out)
        assert not (files.parent / "GITHUB_OUTPUT").exists()
        return
    workflow.compute(out)
    assert attempted == shas
    output = (files.parent / "GITHUB_OUTPUT").read_text()
    if failure == "middle":
        assert {p.stem for p in out.iterdir()} == {shas[0], shas[2]}
        assert "failed=1" in output and shas[1] in (files.parent / "GITHUB_STEP_SUMMARY").read_text()
        workflow.publish(out, 2)
        assert workflow.recorded_merges(Path.cwd()) == {shas[0], shas[2]}
        workflow.publish(files, 3)
        assert workflow.recorded_merges(Path.cwd()) == set(shas)
    else:
        assert not list(out.iterdir())
        assert "count=0" in output
        assert ("failed=3" if failure == "all" else "failed=0") in output


@pytest.mark.parametrize(
    "bad", ["count", "directory", "symlink", "malformed", "kind", "duplicate", "base_commit", "as_of", "extra"]
)
def test_invalid_batch_never_pushes(batch, bad):
    files, shas = batch
    first, second = [files / f"{sha}.jsonl" for sha in shas[:2]]
    if bad == "directory":
        first.unlink()
        first.mkdir()
    elif bad == "symlink":
        target = first.rename(files.parent / "outside")
        first.symlink_to(target)
    elif bad == "malformed":
        first.write_text("oops")
    elif bad == "duplicate":
        second.write_bytes(first.read_bytes())
    elif bad == "extra":
        Path("extra").touch()
        workflow.git("add", "extra")
    elif bad != "count":
        data = json.loads(first.read_bytes())
        if bad == "kind":
            data["kind"] = "experiment"
        else:
            data["body"][bad] = "2000-01-01T00:00:00Z" if bad == "as_of" else "a" * 40
        first.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=r"Unexpected|Wrong|Expected|jsonl"):
        workflow.publish(files, 2 if bad == "count" else 3)
    assert not workflow.recorded_merges(Path.cwd())


@pytest.mark.parametrize("race", ["partial", "all", "exhaust", "edit", "conflict"])
def test_push_races(batch, monkeypatch, race):
    files, shas = batch
    git = workflow.git
    git("clone", "../origin", "../other")
    other = files.parent / "other"
    ledger = other / workflow.LEDGER
    ledger.mkdir(parents=True)
    pushes = []
    original = subprocess.run

    def run(cmd, **kwargs):
        if cmd[:2] == ["git", "push"]:
            pushes.append(cmd)
            if race == "exhaust":
                return subprocess.CompletedProcess(cmd, 1)
            if len(pushes) == 1:
                if race == "edit":
                    (other / workflow.FORECAST_WORKFLOW).write_text("changed")
                    (other / "slo/sli").mkdir(parents=True)
                    (other / "slo/sli/day").touch()
                    git("-C", str(other), "add", ".")
                    git("-C", str(other), "commit", "-m", "day")
                    (other / "slo/sli/day").write_text("edited")
                elif race == "conflict":
                    local = next(workflow.LEDGER.rglob("*.jsonl"))
                    dest = other / local
                    dest.parent.mkdir(parents=True)
                    dest.write_bytes(local.read_bytes() + b" ")
                else:
                    for sha in shas if race == "all" else shas[:1]:
                        (ledger / f"{sha}.jsonl").write_bytes((files / f"{sha}.jsonl").read_bytes())
                git("-C", str(other), "add", ".")
                git("-C", str(other), "commit", "-m", "race")
                git("-C", str(other), "push", "origin", "main")
        return original(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    if race in ("edit", "exhaust", "conflict"):
        with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
            workflow.publish(files, 3)
        assert len(pushes) == (PUSH_ATTEMPTS if race == "exhaust" else 1)
        assert not Path(".git/rebase-merge").exists()
        return
    workflow.publish(files, 3)
    assert len(pushes) == (2 if race == "partial" else 1)
    assert workflow.recorded_merges(Path.cwd()) == set(shas)
    assert len(git("ls-tree", "-r", "origin/main", "--", str(workflow.LEDGER)).splitlines()) == 3
    assert (files.parent / "GITHUB_OUTPUT").exists() == (race == "partial")


@pytest.mark.parametrize("fails", [False, True])
def test_publish_says_it_pushed_and_how_long_it_took(batch, repo_root, fails):
    files, shas = batch
    if fails:
        (files / f"{shas[0]}.jsonl").write_text("oops")
    output, summary = files.parent / "GITHUB_OUTPUT", files.parent / "GITHUB_STEP_SUMMARY"

    done = subprocess.run(
        [sys.executable, str(repo_root / "scripts/forecast_workflow.py"), "publish", str(files), "--count", "3"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert (done.returncode != 0) == fails, done.stderr
    assert re.search(r"publish elapsed: \d+\.\ds", summary.read_text())
    if fails:
        assert not output.exists()
    else:
        assert output.read_text() == "pushed=true\n" and "Published: 3" in summary.read_text()
