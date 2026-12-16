"""The account listings `make demo-down` records for stories 1.2 and 1.5, over canned responses."""

from __future__ import annotations

import copy

import pytest

from scripts.survivor_observations import GONE, KEPT, PARAMETER, survivor_observations
from scripts.teardown_check import AwsError

pytestmark = pytest.mark.p1

AFTER_TEARDOWN = {
    "rds describe-db-instances": {"DBInstances": []},
    "elasticache describe-cache-clusters": {"CacheClusters": []},
    "ssm describe-parameters": {"Parameters": [{"Name": "/elsewhere"}]},
    "ecr describe-repositories": {"repositories": []},
    "sts get-caller-identity": {"Account": "123456789012"},
    "iam list-roles": {"Roles": [{"RoleName": f"recoverable-{n}"} for n in ("check", "forecast", "experiment")]},
    "budgets describe-budgets": {"Budgets": [{"BudgetName": "recoverable-monthly"}]},
    "resource-explorer-2 list-indexes": {"Indexes": [{"Arn": "index"}]},
    "resource-explorer-2 list-views": {"Views": ["arn:aws:resource-explorer-2:us-east-1:1:view/recoverable/abc"]},
}


def _observe(**changed) -> dict[str, tuple[str, str]]:
    responses = copy.deepcopy(AFTER_TEARDOWN) | {name.replace("__", " "): value for name, value in changed.items()}

    def runner(args):
        response = responses[" ".join(args[:2])]
        if isinstance(response, Exception):
            raise response
        return response

    return survivor_observations(runner)


@pytest.mark.covers("1.2:AC-4", "1.5:AC-5")
def test_a_clean_account_passes_both():
    assert {criterion: status for criterion, (status, _) in _observe().items()} == {GONE: "pass", KEPT: "pass"}


@pytest.mark.parametrize(
    ("call", "response", "named"),
    [
        ("rds describe-db-instances", {"DBInstances": [{"DBInstanceIdentifier": "recoverable-postgres"}]}, "postgres"),
        ("elasticache describe-cache-clusters", {"CacheClusters": [{"CacheClusterId": "recoverable-redis"}]}, "redis"),
        ("ssm describe-parameters", {"Parameters": [{"Name": PARAMETER}]}, PARAMETER),
        ("ecr describe-repositories", {"repositories": [{"repositoryName": "recoverable-api"}]}, "recoverable-api"),
    ],
)
@pytest.mark.covers("1.2:AC-4")
def test_a_named_resource_left_behind_fails(call, response, named):
    status, note = _observe(**{call.replace(" ", "__"): response})[GONE]

    assert status == "fail" and named in note


@pytest.mark.parametrize(
    ("call", "response", "named"),
    [
        ("iam list-roles", {"Roles": []}, "recoverable-experiment"),
        ("budgets describe-budgets", {"Budgets": []}, "recoverable-monthly"),
        ("resource-explorer-2 list-indexes", {"Indexes": []}, "index"),
        ("resource-explorer-2 list-views", {"Views": []}, "view"),
    ],
)
@pytest.mark.covers("1.5:AC-5")
def test_a_missing_bootstrap_resource_fails(call, response, named):
    status, note = _observe(**{call.replace(" ", "__"): response})[KEPT]

    assert status == "fail" and named in note


def test_a_failed_listing_blocks_rather_than_passes():
    error = AwsError(["iam", "list-roles"], "An error occurred (AccessDenied) when calling it: no")

    assert _observe(**{"iam__list-roles": error})[KEPT][0] == "blocked"
