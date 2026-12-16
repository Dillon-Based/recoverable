"""What `make demo-down` removed and what it left, read from the account. Read-only.

Stories 1.2 (the database, cache, parameter and repositories are gone) and 1.5 (the bootstrap roles,
budget, index and view remain). Every answer comes from a successful listing, so a failed call is
never read as "gone" or "still there".
"""

from __future__ import annotations

from scripts.teardown_check import AwsError, Runner, aws_cli

GONE = "1.2:AC-4"
KEPT = "1.5:AC-5"
PARAMETER = "/recoverable/postgres/database-url"
REPOSITORIES = tuple(f"recoverable-{name}" for name in ("api", "payments-svc", "ledger-svc", "card-network"))
ROLES = tuple(f"recoverable-{name}" for name in ("check", "forecast", "experiment"))
BUDGET = "recoverable-monthly"
VIEW = "recoverable"


def _removed(runner: Runner) -> tuple[str, str]:
    left = [
        *(
            db["DBInstanceIdentifier"]
            for db in runner(["rds", "describe-db-instances"])["DBInstances"]
            if db["DBInstanceIdentifier"] == "recoverable-postgres"
        ),
        *(
            cache["CacheClusterId"]
            for cache in runner(["elasticache", "describe-cache-clusters"])["CacheClusters"]
            if cache["CacheClusterId"].startswith("recoverable-redis")
        ),
        *(p["Name"] for p in runner(["ssm", "describe-parameters"])["Parameters"] if p["Name"] == PARAMETER),
        *(
            r["repositoryName"]
            for r in runner(["ecr", "describe-repositories"])["repositories"]
            if r["repositoryName"] in REPOSITORIES
        ),
    ]
    if left:
        return "fail", f"Still present after make demo-down: {', '.join(left)}."
    return "pass", "After make demo-down the RDS instance, cache cluster, SSM parameter and ECR repositories are gone."


def _kept(runner: Runner) -> tuple[str, str]:
    account = runner(["sts", "get-caller-identity"])["Account"]
    roles = {role["RoleName"] for role in runner(["iam", "list-roles"])["Roles"]}
    budgets = {b["BudgetName"] for b in runner(["budgets", "describe-budgets", "--account-id", account])["Budgets"]}
    indexes = runner(["resource-explorer-2", "list-indexes"])["Indexes"]
    views = runner(["resource-explorer-2", "list-views"])["Views"]
    missing = [role for role in ROLES if role not in roles]
    if BUDGET not in budgets:
        missing.append(f"budget {BUDGET}")
    if not indexes:
        missing.append("Resource Explorer index")
    if not any(f":view/{VIEW}/" in view for view in views):
        missing.append(f"Resource Explorer view {VIEW}")
    if missing:
        return "fail", f"Missing after make demo-down: {', '.join(missing)}."
    return "pass", "After make demo-down the bootstrap roles, budget, Resource Explorer index and view still exist."


def survivor_observations(runner: Runner = aws_cli) -> dict[str, tuple[str, str]]:
    rows = {}
    for criterion, observe in ((GONE, _removed), (KEPT, _kept)):
        try:
            rows[criterion] = observe(runner)
        except (AwsError, KeyError) as error:
            rows[criterion] = ("blocked", f"Could not list the account after teardown: {type(error).__name__}.")
    return rows
