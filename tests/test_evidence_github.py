"""`make evidence-github` over canned GitHub, git and AWS answers: what it takes to pass."""

from __future__ import annotations

import copy
import json
import subprocess

import pytest

from recoverable.adapters import live_results
from scripts import evidence_github as evidence

pytestmark = pytest.mark.p1

ARN = "arn:aws:iam::123456789012:role/recoverable-forecast"
RECORD = "evidence/ledger/2026/20261216T000000Z-forecast-A.jsonl"
EXPERIMENT = "evidence/ledger/2026/20261216T000001Z-experiment-B.jsonl"
BODY = "\n".join(
    [
        evidence.MARKER,
        "",
        "## Runbook Diffs",
        "",
        "### `make-a-payment`",
        "",
        "### `view-balance`",
        "",
        "## Untested Dependencies",
        "",
        "- `config-svc`",
        "",
        "## Concentration Risks",
        "",
        "- `config-svc`: `make-a-payment`",
    ]
)


def _check(name, started, seconds=45, conclusion="SUCCESS"):
    return {
        "name": name,
        "conclusion": conclusion,
        "startedAt": f"2026-12-15T15:{started}:00Z",
        "completedAt": f"2026-12-15T15:{started}:{seconds:02d}Z",
    }


class World:
    """Everything the producer reads, in a state where every criterion holds."""

    def __init__(self):
        self.runs = {
            name: [{"databaseId": i, "event": event, "conclusion": "success", "headSha": "head", "url": f"run/{i}"}]
            for i, (name, event) in enumerate(
                [
                    ("test.yml", "pull_request"),
                    ("aws-oidc.yml", "workflow_dispatch"),
                    ("experiment.yml", "workflow_dispatch"),
                    ("forecast.yml", "workflow_dispatch"),
                    ("resilience-check.yml", "pull_request"),
                ],
                start=1,
            )
        }
        self.runs["resilience-check.yml"][0]["headSha"] = "checked"
        self.jobs = {
            "pytest (non-live)": "success",
            "terraform validate and test (infra/estate)": "success",
            "import contract (AD-1)": "success",
            "secret scan (AD-15)": "success",
            "publish": "skipped",
        }
        self.log = "arn:aws:sts::***:assumed-role/recoverable-experiment/GitHubActions"
        self.rebase = False
        self.variable = ARN
        self.subject = "repo:o@1/r@2:ref:refs/heads/main"
        self.comments = [{"body": BODY, "created_at": "2026-12-10T00:00:00Z", "updated_at": "2026-12-15T00:00:00Z"}]
        self.checks = [
            _check("resilience check", "41"),
            _check("resilience check", "45"),
            _check("terraform validate and test (infra/estate)", "41"),
        ]
        self.added = [EXPERIMENT]
        self.published = ["A"]
        self.record = {"record_id": "A", "body": {"pr": 83, "merge_commit": "merge", "checked_head": "checked"}}

    def gh(self, *args):
        match args[:2]:
            case ("run", "list"):
                return json.dumps(self.runs[args[3]])
            case ("run", "view"):
                if args[-1] == "--log":
                    return self.log
                return json.dumps({"jobs": [{"name": n, "conclusion": c} for n, c in self.jobs.items()]})
            case ("pr", "list"):
                return json.dumps([{"number": 31, "url": "pr/31", "statusCheckRollup": self.checks}])
            case ("pr", "view"):
                return json.dumps({"headRefName": "fixture"})
            case ("variable", "list"):
                return json.dumps([{"name": "AWS_FORECAST_ROLE_ARN", "value": self.variable}])
            case ("api", path):
                if path.endswith("comments"):
                    return json.dumps(self.comments)
                if path.endswith("pages"):
                    return json.dumps({"html_url": "https://example.test/r/"})
                return json.dumps({"allow_rebase_merge": self.rebase})
        raise AssertionError(args)

    def git(self, *args):
        if args[0] == "ls-files":
            return RECORD
        if args[0] == "show" and args[1].startswith("HEAD:"):
            return json.dumps(self.record)
        if args[0] == "show":
            return "\n".join(self.added if "--diff-filter=A" in args else [RECORD])
        if "--format=%an" in args:
            return "github-actions[bot]\n"
        return "c0ffee\n"

    def aws(self, args):
        condition = {"StringEquals": {"token.actions.githubusercontent.com:sub": self.subject}}
        return {"Role": {"Arn": ARN, "AssumeRolePolicyDocument": {"Statement": [{"Condition": condition}]}}}

    def observe(self):
        site = json.dumps({"forecasts": [{"record_id": r} for r in self.published]}).encode()
        sources = evidence.Sources(self.gh, self.git, self.aws, lambda url: site, lambda sha: sha != "old")
        return evidence.observe(sources)


@pytest.mark.covers(*evidence.OBSERVATIONS)
def test_every_criterion_passes_when_all_it_names_is_seen():
    rows = World().observe()

    criteria = ["1.1:AC-4", "1.5:AC-4", "5.3:AC-1", "5.7:AC-3", "6.4:AC-1", "6.5:verify", "15.4:AC-4", "15.8:verify"]
    assert {criterion: status for criterion, (status, _) in rows.items()} == dict.fromkeys(criteria, "pass"), rows


@pytest.mark.parametrize(
    ("criterion", "attribute", "value"),
    [
        ("1.1:AC-4", "jobs", {"pytest (non-live)": "success"}),
        ("1.5:AC-4", "log", "assumed-role/some-other-role/x"),
        ("5.7:AC-3", "added", []),
        ("15.4:AC-4", "rebase", True),
        ("15.4:AC-4", "variable", "arn:aws:iam::1:role/other"),
        ("15.4:AC-4", "subject", "repo:o@1/r@2:pull_request"),
        ("6.5:verify", "comments", []),
        ("6.5:verify", "comments", [{"body": BODY, "created_at": "1", "updated_at": "1"}]),
        ("15.8:verify", "published", []),
        ("15.8:verify", "record", {"record_id": "A", "body": {"pr": 1, "merge_commit": "m", "checked_head": "x"}}),
    ],
)
def test_what_contradicts_a_criterion_fails_it(criterion, attribute, value):
    world = World()
    setattr(world, attribute, value)

    assert world.observe()[criterion][0] == "fail"


@pytest.mark.parametrize(
    ("criterion", "workflow"),
    [
        ("1.1:AC-4", "test.yml"),
        ("1.5:AC-4", "aws-oidc.yml"),
        ("5.7:AC-3", "experiment.yml"),
        ("15.8:verify", "forecast.yml"),
    ],
)
def test_a_run_of_other_code_is_nothing_to_look_at(criterion, workflow):
    world = World()
    world.runs = copy.deepcopy(world.runs)
    world.runs[workflow][0]["headSha"] = "old"

    assert world.observe()[criterion][0] == "blocked"


def test_same_code_ignores_only_run_outputs(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def commit(path, text):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        git("add", path)
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", path)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    code = commit("code.py", "1")
    commit("evidence/ledger/2026/a.jsonl", "record")
    recorded = commit("runbooks/a.md", "runbook")
    assert live_results.same_code(tmp_path, code)

    commit("evidence/ledger/2026/a.jsonl", "edited")
    assert not live_results.same_code(tmp_path, recorded)
    assert live_results.same_code(tmp_path, "HEAD")
    commit("code.py", "2")
    assert not live_results.same_code(tmp_path, code)
