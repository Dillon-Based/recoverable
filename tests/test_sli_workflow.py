"""The daily SLI workflow (epic-pipeline-slos; spine AD-13).

Static checks read the YAML as text, like `test_experiment_workflow.py`. The dry run pulls the
step scripts out of the workflow and runs them with bash on a scratch clone of a local bare
"origin", with `uv` shimmed to run `recoverable` from this interpreter and the Actions API
served from the recorded run lists.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.support.github_replay import Replay
from tests.test_experiment_workflow import _lines, _runs
from tests.test_workflows import _child, _jobs, _steps, workflow_violations

NAME = "sli.yml"
DAY = "2026-12-10"
RUNS = f"/repos/octo/demo/actions/workflows/resilience-check.yml/runs?status=completed&created={DAY}&per_page=100"
ACTIONLINT = shutil.which("actionlint") or "/opt/homebrew/bin/actionlint"
INPUTS = ("state/graph.json", "services.yaml", "evidence/ledger", "slo/slos.yaml")


def _job(text: str) -> list[str]:
    jobs = _jobs(_lines(text))
    assert list(jobs) == ["harvest", "pages"]
    return jobs["harvest"]


@pytest.fixture
def text(repo_root: Path) -> str:
    return (repo_root / ".github/workflows" / NAME).read_text()


# ---------------------------------------------------------------- static


@pytest.mark.p1
def test_triggers_are_a_daily_schedule_and_manual_dispatch_with_an_optional_day(text: str) -> None:
    on = _child(_lines(text), "on", 0)

    assert re.findall(r"^\s{2}(\w+):", on, re.MULTILINE) == ["schedule", "workflow_dispatch"]
    (cron,) = re.findall(r'cron:\s*"([^"]+)"', on)
    minute, hour, *rest = cron.split()
    assert rest == ["*", "*", "*"] and minute.isdigit() and minute not in ("0", "30")  # off the hour
    assert hour.isdigit() and int(hour) < 12  # after the UTC day it harvests has ended
    assert re.search(r"day:\s*\n(?:\s+.*\n)*?\s+required:\s*false", on)


@pytest.mark.p1
def test_permissions_are_empty_on_top_and_read_actions_write_contents_on_the_job(text: str) -> None:
    own = _child(_job(text), "permissions", 4)

    assert _child(_lines(text), "permissions", 0).strip() == "{}"
    assert re.findall(r"^\s+([\w-]+):\s*(\w+)\s*$", own, re.MULTILINE) == [("actions", "read"), ("contents", "write")]
    assert "id-token" not in own


@pytest.mark.p1
def test_writers_share_one_concurrency_group_and_never_cancel(text: str) -> None:
    concurrency = _child(_job(text), "concurrency", 4)

    assert re.search(r"group:\s*repo-writer\s*$", concurrency, re.MULTILINE)
    assert re.search(r"cancel-in-progress:\s*false", concurrency)


@pytest.mark.p1
def test_there_is_no_aws_step_secret_or_credentials_action(text: str) -> None:
    assert (
        "aws-actions" not in text
        and "secrets." not in text
        and "id-token: write" not in _child(_job(text), "permissions", 4)
    )
    assert "pull_request_target" not in text
    assert workflow_violations(NAME, text) == []
    assert [
        r
        for r in re.findall(r"^\s*(?:- )?uses:\s*(\S+)", text, re.MULTILINE)
        if not re.search(r"@[0-9a-f]{40}$", r) and r != "./.github/workflows/pages.yml"
    ] == []


@pytest.mark.p1
def test_no_expression_reaches_the_shell_and_the_day_is_checked_before_checkout(text: str) -> None:
    steps = _steps(_job(text))

    assert [s for s in steps if "${{" in _runs(s)] == []
    assert "INPUT_DAY: ${{ inputs.day }}" in steps[0] and "GITHUB_TOKEN: ${{ github.token }}" in text
    assert "actions/checkout" not in steps[0] and "actions/checkout" in steps[1]
    assert "^[0-9]{4}-[0-9]{2}-[0-9]{2}$" in steps[0] and "not complete yet" in steps[0]
    assert "ref: main" in steps[1] and "fetch-depth: 0" in steps[1]


@pytest.mark.p1
def test_harvest_then_guard_then_push_with_the_guard_inside_the_retry_loop(text: str) -> None:
    steps = _steps(_job(text))
    harvest = next(i for i, s in enumerate(steps) if "recoverable slo harvest" in _runs(s))
    guard = next(i for i, s in enumerate(steps) if "ledger-guard" in _runs(s))
    push = next(i for i, s in enumerate(steps) if "git push" in _runs(s))
    shell = _runs(steps[push])

    assert harvest < guard < push
    assert shell.index("for attempt in") < shell.index("ledger-guard") < shell.index("git push")
    assert "git rebase --abort" in shell and "git fetch origin main" in shell


@pytest.mark.p1
def test_it_stages_only_the_sli_directory_and_never_forces(text: str) -> None:
    shell = "\n".join(_runs(s) for s in _steps(_job(text)))

    assert re.findall(r"git add (.*)", shell) == ["slo/sli"]
    assert not re.search(r"--force|--force-with-lease|push\s+(-\w*f|\+)", shell)
    assert "git push origin HEAD:main" in shell


@pytest.mark.p1
def test_a_day_already_on_main_skips_every_later_step(text: str) -> None:
    steps = _steps(_job(text))
    exists = next(i for i, s in enumerate(steps) if "id: exists" in s)

    assert 'echo "skip=true" >> "$GITHUB_OUTPUT"' in steps[exists]
    later = steps[exists + 1 :]
    assert any("recoverable slo harvest" in _runs(s) for s in later)
    assert any("git push" in _runs(s) for s in later)
    assert all("steps.exists.outputs.skip != 'true'" in s for s in later)
    assert not any("steps.exists" in s for s in steps[: exists + 1])


@pytest.mark.p1
def test_pages_is_called_only_after_a_push_with_the_experiment_permissions(text: str) -> None:
    jobs = _jobs(_lines(text))
    pages = jobs["pages"]

    assert _child(pages, "uses", 4).strip() == "./.github/workflows/pages.yml"
    assert _child(pages, "needs", 4).strip() == "harvest"
    assert "needs.harvest.outputs.pushed == 'true'" in _child(pages, "if", 4)
    assert _child(pages, "steps", 4) is None
    assert re.findall(r"^\s+([\w-]+):\s*(\w+)\s*$", _child(pages, "permissions", 4), re.MULTILINE) == [
        ("contents", "read"),
        ("pages", "write"),
        ("id-token", "write"),
    ]
    push = next(s for s in _steps(jobs["harvest"]) if "git push" in _runs(s))
    assert "id: push" in push and 'echo "pushed=true" >> "$GITHUB_OUTPUT"' in _runs(push)
    assert re.search(r"pushed:\s*\$\{\{\s*steps\.push\.outputs\.pushed\s*\}\}", _child(jobs["harvest"], "outputs", 4))


@pytest.mark.p1
def test_no_other_workflow_gains_a_schedule_or_push_trigger(repo_root: Path) -> None:
    found = {
        (path.name, trigger)
        for path in (repo_root / ".github/workflows").glob("*.y*ml")
        for trigger in re.findall(r"^\s+(schedule|push):", path.read_text(), re.MULTILINE)
    }
    assert found == {(NAME, "schedule"), ("pages.yml", "push"), ("test.yml", "push"), ("forecast.yml", "push")}


@pytest.mark.p1
def test_actionlint_is_clean(repo_root: Path) -> None:
    if not Path(ACTIONLINT).exists():
        pytest.skip("actionlint is not installed")
    result = subprocess.run([ACTIONLINT, str(repo_root / ".github/workflows" / NAME)], capture_output=True, text=True)

    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------- dry run


def _script(text: str, name: str) -> str:
    step = next(s for s in _steps(_job(text)) if f"name: {name}" in s)
    body = _runs(step)
    first, _, rest = body.partition("\n")
    return textwrap.dedent(rest) if first.strip() == "|" else first.strip()


def _git(cwd: Path, *args: str, env: dict[str, str]) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout


class Scratch:
    """A bare origin on `main`, a clone of it, a `uv` shim and the environment the steps run in."""

    def __init__(self, root: Path, repo_root: Path, api: str) -> None:
        self.root, self.text = root, (repo_root / ".github/workflows" / NAME).read_text()
        (root / "empty-gitconfig").write_text("")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_"))}
        self.env.update(
            GIT_CONFIG_GLOBAL=str(root / "empty-gitconfig"), GIT_CONFIG_SYSTEM=str(root / "empty-gitconfig")
        )
        self.origin, self.work = root / "origin.git", root / "work"
        _git(root, "init", "--bare", "-b", "main", str(self.origin), env=self.env)
        seed = root / "seed"
        for rel in INPUTS:
            src, dst = repo_root / rel, seed / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst) if src.is_dir() else shutil.copy(src, dst)
        _git(root, "init", "-b", "main", str(seed), env=self.env)
        _git(seed, "add", ".", env=self.env)
        _git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "seed", env=self.env)
        _git(seed, "push", str(self.origin), "main", env=self.env)
        _git(root, "clone", str(self.origin), str(self.work), env=self.env)
        self.calls = root / "guard-calls"
        self.race = root / "race.sh"
        shim = root / "bin"
        shim.mkdir()
        uv = shim / "uv"
        uv.write_text(
            "#!/usr/bin/env bash\n"
            'if [[ "$1" == sync ]]; then exit 0; fi\n'
            'if [[ "$1" == run && "$2" == recoverable ]]; then\n'
            "  shift 2\n"
            '  if [[ "$1" == ledger-guard ]]; then\n'
            f"    n=$(( $(cat {self.calls} 2>/dev/null || echo 0) + 1 )); echo $n > {self.calls}\n"
            f'    if [[ "$n" == "${{RACE_AT:-0}}" || ( -n "$RACE_ALL" && "$n" -ge 2 ) ]]; then n=$n bash {self.race}; fi\n'
            "  fi\n"
            f'  exec {sys.executable} -c "from recoverable.cli.main import main; main()" "$@"\n'
            "fi\n"
            "exit 99\n"
        )
        uv.chmod(0o755)
        self.shim = shim
        self.env.update(
            PATH=f"{shim}{os.pathsep}{os.environ['PATH']}",
            GITHUB_API_URL=api,
            GITHUB_REPOSITORY="octo/demo",
            GITHUB_TOKEN="tok",
            GITHUB_RUN_ID="42",
            DAY=DAY,
            GITHUB_OUTPUT=str(root / "output"),
        )

    def step(self, name: str, **extra: str) -> subprocess.CompletedProcess:
        script = self.root / "step.sh"
        script.write_text(_script(self.text, name))
        return subprocess.run(
            ["bash", "-e", str(script)], cwd=self.work, capture_output=True, text=True, env={**self.env, **extra}
        )

    def outputs(self) -> str:
        out = self.root / "output"
        return out.read_text() if out.exists() else ""

    def run_all(self, **extra: str) -> subprocess.CompletedProcess:
        for name in ("Skip a day that is already on main", "Harvest the day", "Ledger guard", "Commit and push"):
            if "skip=true" in self.outputs() and name != "Skip a day that is already on main":
                break
            done = self.step(name, **extra)
            if done.returncode:
                return done
        return done

    def origin_log(self) -> list[str]:
        return _git(self.origin, "log", "--format=%s", "main", env=self.env).splitlines()

    def race_commit(self, path: str, content: str) -> None:
        """Make the origin gain a commit when the next guard runs, so the push loses."""
        self.race.write_text(
            f"set -e\nrm -rf {self.root}/racer\ngit clone -q {self.origin} {self.root}/racer\ncd {self.root}/racer\n"
            f"mkdir -p $(dirname {path})\nprintf '%s\\n' '{content}' > {path}\ngit add .\n"
            "git -c user.name=r -c user.email=r@r commit -q -m racer\ngit push -q origin HEAD:main\n"
        )


@pytest.fixture
def scratch(tmp_path: Path, repo_root: Path):
    replay = Replay("", {("GET", RUNS): ["runs-page-one"], ("GET", RUNS + "&page=2"): ["runs-page-two"]})
    server, api = replay.serve()
    try:
        scratch = Scratch(tmp_path, repo_root, api)
        scratch.replay = replay
        yield scratch
    finally:
        server.shutdown()


@pytest.mark.p1
def test_a_run_commits_the_days_file_once_and_a_second_run_does_nothing(scratch: Scratch) -> None:
    first = scratch.run_all()

    assert first.returncode == 0, first.stdout + first.stderr
    assert scratch.origin_log() == [f"sli: harvest {DAY}", "seed"]
    files = _git(scratch.origin, "show", "--name-only", "--format=", "main", env=scratch.env).split()
    assert files == [f"slo/sli/{DAY}.jsonl"]
    assert "pushed=true" in scratch.outputs()
    calls = len(scratch.replay.requests)

    (scratch.root / "output").unlink()
    second = scratch.run_all()

    assert second.returncode == 0, second.stdout + second.stderr
    assert "skip=true" in scratch.outputs() and "pushed" not in scratch.outputs()
    assert scratch.origin_log() == [f"sli: harvest {DAY}", "seed"]
    assert len(scratch.replay.requests) == calls


@pytest.mark.p1
def test_a_lost_race_rebases_onto_the_new_main_and_pushes(scratch: Scratch) -> None:
    scratch.race_commit("NOTES.md", "someone else")
    scratch.env["RACE_AT"] = "2"  # the first guard inside the push loop

    result = scratch.run_all()

    assert result.returncode == 0, result.stdout + result.stderr
    assert "lost a race" in result.stdout and "pushed=true" in scratch.outputs()
    assert scratch.origin_log() == [f"sli: harvest {DAY}", "racer", "seed"]


@pytest.mark.p1
def test_a_rebase_conflict_aborts_the_rebase_and_fails_without_pushing(scratch: Scratch) -> None:
    scratch.race_commit(f"slo/sli/{DAY}.jsonl", "someone else harvested it")
    scratch.env["RACE_AT"] = "2"

    result = scratch.run_all()

    assert result.returncode == 1 and "Rebase conflict" in result.stderr
    assert "pushed" not in scratch.outputs()
    assert scratch.origin_log() == ["racer", "seed"]
    assert not (scratch.work / ".git/rebase-merge").exists() and not (scratch.work / ".git/rebase-apply").exists()


@pytest.mark.p1
def test_losing_the_race_on_every_attempt_fails_after_five(scratch: Scratch) -> None:
    scratch.race_commit("NOTES-$n.md", "someone else")
    scratch.env["RACE_ALL"] = "1"

    result = scratch.run_all()

    assert result.returncode == 1 and "Could not push after 5 attempts" in result.stderr
    assert result.stdout.count("lost a race") == 5 and "pushed" not in scratch.outputs()
    assert scratch.origin_log() == ["racer"] * 5 + ["seed"]


@pytest.mark.p1
def test_a_modified_existing_sli_file_stops_the_push(scratch: Scratch) -> None:
    other = scratch.work / "slo/sli/2026-12-09.jsonl"
    other.parent.mkdir(parents=True)
    other.write_text("original\n")
    _git(scratch.work, "add", ".", env=scratch.env)
    _git(scratch.work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "an earlier day", env=scratch.env)
    _git(scratch.work, "push", "origin", "main", env=scratch.env)
    other.write_text("tampered\n")

    result = scratch.run_all()

    assert result.returncode == 1 and "pushed" not in scratch.outputs()
    assert scratch.origin_log() == ["an earlier day", "seed"]


@pytest.mark.p1
def test_a_harvest_failure_writes_nothing_and_pushes_nothing(tmp_path: Path, repo_root: Path) -> None:
    replay = Replay("", {("GET", RUNS): ["forbidden"]})
    server, api = replay.serve()
    try:
        scratch = Scratch(tmp_path, repo_root, api)
        result = scratch.run_all()
    finally:
        server.shutdown()

    assert result.returncode == 1 and "403" in result.stderr
    assert not (scratch.work / f"slo/sli/{DAY}.jsonl").exists()
    assert scratch.origin_log() == ["seed"]


# ---------------------------------------------------------------- the day step


# The day the step runs on. A fixed date keeps the "unfinished day" and "yesterday" cases
# from flipping when a run straddles UTC midnight.
FAKE_TODAY = "2026-12-10"
FAKE_YESTERDAY = "2026-12-09"


def _date_shim(directory: Path) -> Path:
    """A `date` for the forms the step uses, reading today from FAKE_TODAY; others fail loudly."""
    shim = directory / "date"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\nfrom datetime import datetime, timedelta\n"
        "args = sys.argv[1:]\n"
        "now = datetime.strptime(os.environ['FAKE_TODAY'], '%Y-%m-%d').date()\n"
        "if args == ['-u', '+%F']:\n    day = now\n"
        "elif args == ['-u', '-d', 'yesterday', '+%F']:\n    day = now - timedelta(days=1)\n"
        "elif len(args) == 4 and args[:2] == ['-u', '-d'] and args[3] == '+%F':\n"
        "    try:\n        day = datetime.strptime(args[2], '%Y-%m-%d').date()\n"
        "    except ValueError:\n        sys.exit(1)\n"
        "else:\n    sys.exit(f'date shim: unsupported form {args}; teach the shim this form')\n"
        "print(day.isoformat())\n"
    )
    shim.chmod(0o755)
    return shim


def _resolve(text: str, tmp_path: Path, day: str) -> tuple[subprocess.CompletedProcess, str]:
    _date_shim(tmp_path)
    output = tmp_path / "output"
    output.write_text("")
    script = tmp_path / "day.sh"
    script.write_text(_script(text, "Resolve the day"))
    done = subprocess.run(
        ["bash", "-e", str(script)],
        capture_output=True,
        text=True,
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "INPUT_DAY": day,
            "GITHUB_OUTPUT": str(output),
            "FAKE_TODAY": FAKE_TODAY,
        },
    )
    assert "date shim: unsupported form" not in done.stderr, done.stderr
    return done, output.read_text()


@pytest.mark.p1
@pytest.mark.parametrize(
    "day",
    ["tomorrow", "2026-13-01", "2026-02-30", "26-12-01", "2026-12-01 ", "2999-01-01", "2026-12-01; id", FAKE_TODAY],
)
def test_a_malformed_future_or_unfinished_day_fails_with_a_message_and_no_output(
    text: str, tmp_path: Path, day: str
) -> None:
    done, output = _resolve(text, tmp_path, day)

    assert done.returncode == 1 and done.stderr.strip() and output == ""


@pytest.mark.p1
def test_a_given_day_is_used_and_the_default_is_yesterday_in_utc(text: str, tmp_path: Path) -> None:
    given, output = _resolve(text, tmp_path, "2026-12-01")
    assert given.returncode == 0 and output == "day=2026-12-01\n"

    default, output = _resolve(text, tmp_path, "")
    assert default.returncode == 0
    assert output == f"day={FAKE_YESTERDAY}\n"
