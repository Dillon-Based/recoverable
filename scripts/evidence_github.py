"""Record what GitHub and the AWS account show for the criteria no test run can observe.

    make evidence-github

Read-only. A criterion passes only when everything it names was seen; `blocked` means
there was nothing to look at yet (the note says what to run), and `fail` means what was
seen contradicts it. A workflow run counts when it ran the code HEAD has.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

from recoverable.adapters import live_results
from scripts.teardown_check import AwsError, Runner, aws_cli

PRODUCER = "make evidence-github"
EXAMPLE_BRANCH = "example/config-svc"
MARKER = "<!-- recoverable:resilience-check -->"
FORECAST_ROLE = "recoverable-forecast"
PYTEST_JOB = "pytest (non-live)"
TERRAFORM_JOB = "terraform validate and test (infra/estate)"
IMPORTS_JOB = "import contract (AD-1)"
SECRETS_JOB = "secret scan (AD-15)"
CHECK_LIMIT_S = 120

Verdict = tuple[str, str]


class Blocked(Exception):
    """There is nothing to observe yet."""


@dataclass
class Sources:
    gh: Callable[..., str]  # `gh <args>` output
    git: Callable[..., str]  # `git <args>` output
    aws: Runner
    fetch: Callable[[str], bytes]
    same_code: Callable[[str], bool]

    def json(self, *args: str):
        return json.loads(self.gh(*args))


def _require(condition: object, message: str) -> None:
    if not condition:
        raise Blocked(message)


def _runs(sources: Sources, workflow: str, *extra: str) -> list[dict]:
    fields = "databaseId,event,conclusion,headSha,url"
    return sources.json("run", "list", "--workflow", workflow, "--limit", "40", "--json", fields, *extra)


def _run_of_head(sources: Sources, workflow: str, event: str | None, instead: str) -> dict:
    """The newest successful run of `workflow` on HEAD's code."""
    for run in _runs(sources, workflow):
        if run["conclusion"] == "success" and event in (None, run["event"]) and sources.same_code(run["headSha"]):
            return run
    raise Blocked(f"No successful {workflow} run on this code. {instead}")


def _job_results(sources: Sources, run: dict) -> dict[str, str]:
    jobs = sources.json("run", "view", str(run["databaseId"]), "--json", "jobs")["jobs"]
    return {job["name"]: job["conclusion"] for job in jobs}


def _jobs_passed(sources: Sources, run: dict, *names: str) -> Verdict:
    results = _job_results(sources, run)
    failed = [name for name in names if results.get(name) != "success"]
    if failed:
        return "fail", f"{run['url']}: not successful: {', '.join(failed)}."
    return "pass", f"{run['url']}: {', '.join(names)} succeeded."


def pull_request_ci(sources: Sources) -> Verdict:
    run = _run_of_head(
        sources, "test.yml", "pull_request", "Merge through a pull request that is up to date with main."
    )
    return _jobs_passed(sources, run, PYTEST_JOB, IMPORTS_JOB, SECRETS_JOB)


def suite_and_validate(sources: Sources) -> Verdict:
    run = _run_of_head(sources, "test.yml", None, "Wait for the test workflow on main.")
    return _jobs_passed(sources, run, PYTEST_JOB, TERRAFORM_JOB)


def oidc_dispatch(sources: Sources) -> Verdict:
    run = _run_of_head(sources, "aws-oidc.yml", "workflow_dispatch", "Run `gh workflow run aws-oidc.yml`.")
    log = sources.gh("run", "view", str(run["databaseId"]), "--log")
    if ":assumed-role/recoverable-experiment/" not in log:
        return "fail", f"{run['url']}: the log does not show the recoverable-experiment role."
    return "pass", f"{run['url']}: dispatched, and it printed the assumed recoverable-experiment role."


def experiment_dispatch(sources: Sources) -> Verdict:
    run = _run_of_head(
        sources,
        "experiment.yml",
        "workflow_dispatch",
        "With the estate up, run `gh workflow run experiment.yml -f component=api`, then `git pull`.",
    )
    message = f"workflow run {run['databaseId']}"
    commits = sources.git("log", "--format=%H", f"--grep={message}$", "HEAD").split()
    _require(commits, f"The commit from {message} is not in HEAD; run `git pull`.")
    added = [
        path
        for commit in commits
        for path in sources.git("show", "--name-only", "--diff-filter=A", "--format=", commit).split()
        if path.startswith("evidence/ledger/") and "-experiment-" in path
    ]
    if len(added) != 1:
        return "fail", f"{run['url']}: added {len(added)} Experiment Records, expected one."
    return "pass", f"{run['url']}: the dispatch added {added[0]} on main."


def forecast_role(sources: Sources) -> Verdict:
    rebase = sources.json("api", "repos/{owner}/{repo}")["allow_rebase_merge"]
    variables = {v["name"]: v["value"] for v in sources.json("variable", "list", "--json", "name,value")}
    role = sources.aws(["iam", "get-role", "--role-name", FORECAST_ROLE])["Role"]
    subjects = []
    for statement in role["AssumeRolePolicyDocument"]["Statement"]:
        equals = statement.get("Condition", {}).get("StringEquals", {})
        subjects.append(equals.get("token.actions.githubusercontent.com:sub", ""))
    wrong = []
    if not subjects or not all(isinstance(s, str) and s.endswith(":ref:refs/heads/main") for s in subjects):
        wrong.append("the role trust is not limited to main")
    if variables.get("AWS_FORECAST_ROLE_ARN") != role["Arn"]:
        wrong.append("AWS_FORECAST_ROLE_ARN is not the role's ARN")
    if rebase is not False:
        wrong.append("rebase merging is allowed")
    if wrong:
        return "fail", "; ".join(wrong) + "."
    return "pass", "The applied role trusts main only, AWS_FORECAST_ROLE_ARN is its ARN and rebase merging is off."


def _example_pr(sources: Sources) -> dict:
    fields = "number,url,state,statusCheckRollup,headRefName"
    found = sources.json("pr", "list", "--state", "open", "--head", EXAMPLE_BRANCH, "--json", fields)
    _require(found, f"No open pull request from {EXAMPLE_BRANCH}.")
    return found[0]


def _finished_checks(pr: dict, name: str) -> list[dict]:
    checks = [c for c in pr["statusCheckRollup"] if c["name"] == name and c["conclusion"] not in ("CANCELLED", "")]
    return sorted(checks, key=lambda c: c["startedAt"])


def example_terraform(sources: Sources) -> Verdict:
    pr = _example_pr(sources)
    checks = _finished_checks(pr, TERRAFORM_JOB)
    _require(checks, f"{pr['url']} has no {TERRAFORM_JOB} check.")
    if checks[-1]["conclusion"] != "SUCCESS":
        return "fail", f"{pr['url']}: {TERRAFORM_JOB} did not succeed."
    return "pass", f"{pr['url']}: {TERRAFORM_JOB} succeeded on {EXAMPLE_BRANCH}."


def _seconds(check: dict) -> float:
    start, end = (datetime.fromisoformat(check[key]) for key in ("startedAt", "completedAt"))
    return (end - start).total_seconds()


def example_comment(sources: Sources) -> Verdict:
    pr = _example_pr(sources)
    checks = _finished_checks(pr, "resilience check")
    successes = [c for c in checks if c["conclusion"] == "SUCCESS"]
    _require(len(successes) >= 2, f"{pr['url']} needs two successful resilience checks; add and remove a label.")
    comments = sources.json("api", f"repos/{{owner}}/{{repo}}/issues/{pr['number']}/comments")
    marked = [c for c in comments if c["body"].startswith(MARKER)]

    def section(body: str, title: str) -> str:
        return body.partition(f"\n## {title}\n")[2].partition("\n## ")[0]

    wrong = []
    if checks[-1]["conclusion"] != "SUCCESS":
        wrong.append("the latest check did not pass")
    if _seconds(successes[-1]) >= CHECK_LIMIT_S:
        wrong.append(f"the check took {_seconds(successes[-1]):.0f}s")
    if len(marked) != 1:
        wrong.append(f"{len(marked)} marked comments")
    else:
        body = marked[0]["body"]
        for heading in ("Untested Dependencies", "Concentration Risks"):
            if "`config-svc`" not in section(body, heading):
                wrong.append(f"config-svc is not under {heading}")
        diffs = section(body, "Runbook Diffs")
        for service in ("make-a-payment", "view-balance"):
            if f"### `{service}`" not in diffs:
                wrong.append(f"no Runbook Diff for {service}")
        if marked[0]["updated_at"] <= marked[0]["created_at"]:
            wrong.append("no later run updated the comment")
    if wrong:
        return "fail", f"{pr['url']}: {'; '.join(wrong)}."
    return "pass", (
        f"{pr['url']}: open, its check passed in {_seconds(successes[-1]):.0f}s, and its one comment, updated by a "
        "later run, names config-svc as Untested and a Concentration Risk with both Runbook Diffs."
    )


def _latest_forecast(sources: Sources) -> tuple[str, dict]:
    """The newest committed Change Forecast Record whose pull request had a check to compare."""
    records = []
    for path in sources.git("ls-files", "evidence/ledger").split():
        if "-forecast-" not in path:
            continue
        record = json.loads(sources.git("show", f"HEAD:{path}"))
        if record["body"]["checked_head"]:
            records.append((record["record_id"], path, record))
    _require(records, "No Change Forecast Record with a checked_head is committed.")
    _, path, record = max(records)
    return path, record


def merged_forecast(sources: Sources) -> Verdict:
    path, record = _latest_forecast(sources)
    body = record["body"]
    dispatch = _run_of_head(
        sources, "forecast.yml", "workflow_dispatch", "Run `gh workflow run forecast.yml --ref main`."
    )
    pr = sources.json("pr", "view", str(body["pr"]), "--json", "headRefName")
    checks = _runs(sources, "resilience-check.yml", "--branch", pr["headRefName"])
    _require(checks, f"No resilience check runs remain for pull request {body['pr']}.")
    commit = sources.git("log", "--format=%H", "--diff-filter=A", "-1", "HEAD", "--", path).strip()
    author = sources.git("log", "--format=%an", "-1", commit).strip()
    changed = sources.git("show", "--name-only", "--format=", commit).split()
    same_merge = [
        p
        for p in sources.git("ls-files", "evidence/ledger").split()
        if "-forecast-" in p and body["merge_commit"] in sources.git("show", f"HEAD:{p}")
    ]
    pages = sources.json("api", "repos/{owner}/{repo}/pages")["html_url"]
    site = json.loads(sources.fetch(pages.rstrip("/") + "/data/site-data.json"))

    wrong = []
    completed = next((run for run in checks if run["conclusion"] in ("success", "failure")), {})
    if completed.get("headSha") != body["checked_head"]:
        wrong.append("checked_head is not the last check run's head")
    if len(same_merge) != 1:
        wrong.append(f"{len(same_merge)} records name its merge commit")
    if author != "github-actions[bot]" or not all(p.startswith("evidence/ledger/") for p in changed):
        wrong.append("the commit that added it is not the workflow's, or changed more than the ledger")
    if record["record_id"] not in {entry["record_id"] for entry in site["forecasts"]}:
        wrong.append("the published dashboard does not list it")
    if _job_results(sources, dispatch).get("publish") != "skipped":
        wrong.append("the dispatch run published")
    if wrong:
        return "fail", f"{path}: {'; '.join(wrong)}."
    return "pass", (
        f"{path} for pull request {body['pr']}: added by the workflow, checked_head matches, published, "
        f"and the dispatch {dispatch['url']} wrote no file."
    )


OBSERVATIONS: dict[str, Callable[[Sources], Verdict]] = {
    "1.1:AC-4": pull_request_ci,
    "1.5:AC-4": oidc_dispatch,
    "5.3:AC-1": suite_and_validate,
    "5.7:AC-3": experiment_dispatch,
    "6.4:AC-1": example_terraform,
    "6.5:verify": example_comment,
    "15.4:AC-4": forecast_role,
    "15.8:verify": merged_forecast,
}


def observe(sources: Sources) -> dict[str, Verdict]:
    rows = {}
    for criterion, check in OBSERVATIONS.items():
        try:
            rows[criterion] = check(sources)
        except Blocked as reason:
            rows[criterion] = ("blocked", str(reason))
        except (AwsError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            rows[criterion] = ("blocked", f"Could not look: {type(error).__name__}: {str(error)[:200]}")
    return rows


def _command(program: str) -> Callable[..., str]:
    def run(*args: str) -> str:
        return subprocess.run([program, *args], capture_output=True, text=True, check=True).stdout

    return run


def _fetch(url: str) -> bytes:
    _require(re.match(r"https://", url), "The published site has no https address.")
    with urlopen(url, timeout=20) as response:  # noqa: S310 - checked to be https
        return response.read()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-results", required=True, type=Path)
    args = parser.parse_args(argv)
    root = Path.cwd()
    git = _command("git")
    head = git("rev-parse", "HEAD").strip()
    changes = live_results.code_changes(root, untracked=True)
    if changes:
        print(f"WARNING: these results will not count, uncommitted changes to: {', '.join(changes)}", file=sys.stderr)
    source = "" if changes else head
    sources = Sources(_command("gh"), git, aws_cli, _fetch, lambda commit: _same_code(root, commit))
    rows = observe(sources)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    results = [
        record
        for criterion, (status, note) in rows.items()
        for record in live_results.observed(PRODUCER, [criterion], status, note, now, source)
    ]
    live_results.record(args.live_results, results, source, now, producer=PRODUCER, dirty=bool(changes))
    for criterion, (status, note) in rows.items():
        print(f"{status:8} {criterion:12} {note}")
    return 0 if all(status == "pass" for status, _ in rows.values()) else 1


def _same_code(root: Path, commit: str) -> bool:
    """A run's commit may be a pull request head this clone has not fetched."""
    if subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=root, check=False).returncode:
        subprocess.run(["git", "fetch", "--quiet", "origin", commit], cwd=root, check=False)
    try:
        return live_results.same_code(root, commit)
    except subprocess.CalledProcessError:
        return False


if __name__ == "__main__":
    sys.exit(main())
