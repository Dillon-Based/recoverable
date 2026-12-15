"""Static checks on infra/bootstrap over its scrubbed mock-provider plan: the CI
roles are least-privilege (P0-003) and the two layers never share tags (P1-009)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

ACCOUNT = "000000000000"
SUBJECT = "repo:Dillon-Based@111303439/recoverable@1487421023"
OIDC_PROVIDER = f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"
SWITCH = f"arn:aws:ssm:us-east-1:{ACCOUNT}:parameter/recoverable/card-network/mode"
DEMO_TASKS = f"arn:aws:ecs:us-east-1:{ACCOUNT}:task/recoverable-demo/*"
BLACKHOLE_DOCUMENT = "arn:aws:ssm:us-east-1::document/AWSFIS-Run-Network-Blackhole-Port-ECS"
RESOURCE_TAG = {"StringEquals": {"aws:ResourceTag/recoverable:demo": "true"}}
REQUEST_TAG = {"StringEquals": {"aws:RequestTag/recoverable:demo": "true"}}

# Every mutation the experiment role may hold: (action, resource) -> its required
# condition. SendCommand and PutParameter are listed too, so nothing else passes.
FIS = f"arn:aws:fis:us-east-1:{ACCOUNT}"
EC2_GROUPS = f"arn:aws:ec2:us-east-1:{ACCOUNT}:security-group/*"
MUTATIONS = {
    ("fis:StartExperiment", f"{FIS}:experiment-template/*"): RESOURCE_TAG,
    ("fis:StartExperiment", f"{FIS}:experiment/*"): REQUEST_TAG,
    ("fis:TagResource", f"{FIS}:experiment/*"): REQUEST_TAG,
    ("fis:StopExperiment", f"{FIS}:experiment/*"): RESOURCE_TAG,
    ("ecs:StopTask", DEMO_TASKS): RESOURCE_TAG,
    ("ec2:RevokeSecurityGroupIngress", EC2_GROUPS): RESOURCE_TAG,
    ("ec2:AuthorizeSecurityGroupIngress", EC2_GROUPS): RESOURCE_TAG,
    ("rds:RebootDBInstance", f"arn:aws:rds:us-east-1:{ACCOUNT}:db:*"): RESOURCE_TAG,
    ("ssm:SendCommand", BLACKHOLE_DOCUMENT): None,
    ("ssm:SendCommand", f"arn:aws:ssm:us-east-1:{ACCOUNT}:managed-instance/*"): {
        "StringLike": {"ssm:resourceTag/ECS_TASK_ARN": DEMO_TASKS}
    },
    ("ssm:PutParameter", SWITCH): None,
}
READ_ACTION = re.compile(r"^[a-z0-9-]+:(Describe|Get|List)[A-Za-z]+$")
# Pinned exactly: ssm:GetParameters or s3:GetObject would expose the DSN or estate state.
EXPERIMENT_READS = [
    "ec2:DescribeAvailabilityZones",
    "ec2:DescribeNetworkInterfaces",
    "ec2:DescribeSecurityGroupRules",
    "ec2:DescribeSecurityGroups",
    "ec2:DescribeSubnets",
    "ecs:DescribeClusters",
    "ecs:DescribeServices",
    "ecs:DescribeTaskDefinition",
    "ecs:DescribeTasks",
    "ecs:ListServices",
    "ecs:ListTagsForResource",
    "ecs:ListTasks",
    "elasticloadbalancing:DescribeLoadBalancers",
    "elasticloadbalancing:DescribeTags",
    "elasticloadbalancing:DescribeTargetGroups",
    "elasticloadbalancing:DescribeTargetHealth",
    "fis:GetAction",
    "fis:GetExperiment",
    "fis:GetExperimentTemplate",
    "fis:ListActions",
    "fis:ListExperimentResolvedTargets",
    "fis:ListExperimentTemplates",
    "fis:ListExperiments",
    "fis:ListTagsForResource",
    "rds:DescribeDBInstances",
    "rds:DescribeEvents",
    "rds:ListTagsForResource",
    "ssm:DescribeInstanceInformation",
    "ssm:GetCommandInvocation",
    "ssm:ListCommandInvocations",
    "ssm:ListCommands",
    "tag:GetResources",
]


def _plan(repo_root: Path, layer: str = "bootstrap") -> dict:
    return json.loads((repo_root / f"tests/fixtures/{layer}/empty-plan.json").read_text())


def _managed(plan: dict) -> dict[str, dict]:
    return {r["address"]: r for r in plan["resource_changes"] if r["mode"] == "managed"}


def _after(plan: dict, address: str) -> dict:
    return _managed(plan)[address]["change"]["after"]


def _list(value: object) -> list:
    return value if isinstance(value, list) else [value]


def _statements(document: str) -> list[dict]:
    statements = json.loads(document)["Statement"]
    for statement in statements:
        assert statement["Effect"] == "Allow"
        assert not {"NotAction", "NotResource", "NotPrincipal"} & statement.keys()
    return statements


def _policy(plan: dict, role: str) -> list[dict]:
    return _statements(_after(plan, f"aws_iam_role_policy.{role}")["policy"])


def _assert_only_these_roles_and_policies(plan: dict) -> None:
    """Only the three named roles and their inline policies."""
    iam = sorted(a for a, r in _managed(plan).items() if r["type"].startswith("aws_iam_"))
    assert iam == [
        "aws_iam_role.check",
        "aws_iam_role.experiment",
        "aws_iam_role.forecast",
        "aws_iam_role_policy.check",
        "aws_iam_role_policy.experiment",
        "aws_iam_role_policy.forecast",
    ]
    for role in ("check", "experiment", "forecast"):
        after = _after(plan, f"aws_iam_role.{role}")
        assert after["name"] == f"recoverable-{role}"
        assert not after.get("managed_policy_arns") and not after.get("inline_policy")
        assert _after(plan, f"aws_iam_role_policy.{role}")["name"]


def _assert_trust(plan: dict, role: str, context: str) -> None:
    statements = _statements(_after(plan, f"aws_iam_role.{role}")["assume_role_policy"])
    assert statements == [
        {
            "Effect": "Allow",
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Principal": {"Federated": OIDC_PROVIDER},
            "Condition": {
                "StringEquals": {
                    "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                    "token.actions.githubusercontent.com:sub": f"{SUBJECT}:{context}",
                }
            },
        }
    ]


def _assert_check_role(plan: dict) -> None:
    _assert_only_these_roles_and_policies(plan)
    _assert_trust(plan, "check", "pull_request")
    _assert_trust(plan, "forecast", "ref:refs/heads/main")
    assert _after(plan, "aws_iam_role_policy.forecast")["policy"] == _after(plan, "aws_iam_role_policy.check")["policy"]
    actions = [a for s in _policy(plan, "check") for a in _list(s["Action"])]
    assert all(READ_ACTION.match(a) for a in actions), actions
    # Pinned exactly: a read such as s3:GetObject on state would leak the DB password.
    assert sorted(actions) == ["ec2:DescribeAccountAttributes", "ec2:DescribeAvailabilityZones"]


def _assert_experiment_trust(plan: dict) -> None:
    _assert_only_these_roles_and_policies(plan)
    _assert_trust(plan, "experiment", "environment:experiments")


def _assert_mutations_are_conditioned(plan: dict) -> None:
    found, reads = set(), set()
    triples = [
        (statement, action, resource)
        for statement in _policy(plan, "experiment")
        for action in _list(statement["Action"])
        for resource in _list(statement["Resource"])
    ]
    for statement, action, resource in triples:
        assert "*" not in action and "?" not in action, action
        if action in ("ssm:GetParameter", "ssm:ListTagsForResource"):
            assert resource == SWITCH, resource
        elif READ_ACTION.match(action):
            reads.add(action)
        else:
            assert (action, resource) in MUTATIONS, (action, resource)
            assert statement.get("Condition") == MUTATIONS[action, resource], (action, resource)
            found.add((action, resource))
    assert found == MUTATIONS.keys()
    assert sorted(reads) == sorted(EXPERIMENT_READS)


def _assert_put_parameter_is_only_the_switch(plan: dict) -> None:
    for role in ("check", "experiment", "forecast"):
        resources = [
            r
            for s in _policy(plan, role)
            for a in _list(s["Action"])
            if a == "ssm:PutParameter"
            for r in _list(s["Resource"])
        ]
        assert resources == ([SWITCH] if role == "experiment" else [])


P0_003 = (
    _assert_check_role,
    _assert_experiment_trust,
    _assert_mutations_are_conditioned,
    _assert_put_parameter_is_only_the_switch,
)


@pytest.mark.p0
@pytest.mark.parametrize("assertion", P0_003, ids=lambda f: f.__name__.removeprefix("_assert_"))
@pytest.mark.covers("1.5:AC-1", "1.5:AC-2")
def test_ci_roles_are_least_privilege(repo_root: Path, assertion: Callable[[dict], None]) -> None:
    assertion(_plan(repo_root))


def _edit_policy(plan: dict, address: str, field: str, edit: Callable[[list], None]) -> None:
    after = _after(plan, address)
    document = json.loads(after[field])
    edit(document["Statement"])
    after[field] = json.dumps(document)


def _statement(statements: list, sid: str) -> dict:
    return next(s for s in statements if s.get("Sid") == sid)


def _experiment(edit: Callable[[list], None]) -> Callable[[dict], None]:
    return lambda plan: _edit_policy(plan, "aws_iam_role_policy.experiment", "policy", edit)


def _trust(role: str, edit: Callable[[dict], None]) -> Callable[[dict], None]:
    return lambda plan: _edit_policy(
        plan, f"aws_iam_role.{role}", "assume_role_policy", lambda statements: edit(statements[0])
    )


def _check_action(action: str) -> Callable[[dict], None]:
    return lambda plan: _edit_policy(
        plan, "aws_iam_role_policy.check", "policy", lambda statements: statements[0]["Action"].append(action)
    )


def _attach_managed_policy(plan: dict) -> None:
    plan["resource_changes"].append(
        {
            "address": "aws_iam_role_policy_attachment.check",
            "mode": "managed",
            "type": "aws_iam_role_policy_attachment",
            "change": {"after": {"policy_arn": "arn:aws:iam::aws:policy/ReadOnlyAccess"}},
        }
    )


REGRESSIONS = {
    "forecast trusts other refs": (_assert_check_role, _trust("forecast", lambda s: s.update(Condition={}))),
    "forecast reads state": (
        _assert_check_role,
        lambda plan: _edit_policy(
            plan, "aws_iam_role_policy.forecast", "policy", lambda s: s[0]["Action"].append("s3:GetObject")
        ),
    ),
    "check role injects": (_assert_check_role, _check_action("fis:StartExperiment")),
    "check role reads state": (_assert_check_role, _check_action("s3:GetObject")),
    "check role gets a managed policy": (_assert_check_role, _attach_managed_policy),
    "check role trusts any ref": (
        _assert_check_role,
        _trust(
            "check",
            lambda s: s.update(Condition={"StringLike": {"token.actions.githubusercontent.com:sub": f"{SUBJECT}:*"}}),
        ),
    ),
    "experiment role trusts pull requests": (
        _assert_experiment_trust,
        _trust(
            "experiment",
            lambda s: s["Condition"]["StringEquals"].update(
                {
                    "token.actions.githubusercontent.com:sub": [
                        f"{SUBJECT}:environment:experiments",
                        f"{SUBJECT}:pull_request",
                    ]
                }
            ),
        ),
    ),
    "untagged template startable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "StartFromDemoTemplate").pop("Condition")),
    ),
    "templates taggable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "TagExperiment").update(Resource=f"{FIS}:*")),
    ),
    "untagged task stoppable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "StopDemoTask").pop("Condition")),
    ),
    "any instance commandable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "SendToDemoTaskInstances").pop("Condition")),
    ),
    "any document sendable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "SendBlackholeDocument").update(Resource="*")),
    ),
    "wildcard action": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "Reads")["Action"].append("ssm:*")),
    ),
    "any parameter readable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "Reads")["Action"].append("ssm:GetParameter")),
    ),
    "any parameter's tags readable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "Reads")["Action"].append("ssm:ListTagsForResource")),
    ),
    "parameters readable by path": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "Reads")["Action"].append("ssm:GetParametersByPath")),
    ),
    "estate state readable": (
        _assert_mutations_are_conditioned,
        _experiment(lambda s: _statement(s, "Reads")["Action"].append("s3:GetObject")),
    ),
    "any parameter writable": (
        _assert_put_parameter_is_only_the_switch,
        _experiment(lambda s: _statement(s, "CardNetworkSwitch").update(Resource="*")),
    ),
}


@pytest.mark.p0
@pytest.mark.parametrize("name", REGRESSIONS)
@pytest.mark.covers("1.5:AC-1")
def test_role_checks_reject_regressions(repo_root: Path, name: str) -> None:
    assertion, mutate = REGRESSIONS[name]
    plan = _plan(repo_root)
    mutate(plan)
    with pytest.raises(AssertionError):
        assertion(plan)


# --- The fixture matches the source --------------------------------------------


def _assert_current_source(plan: dict, bootstrap: Path) -> None:
    files = [*sorted(bootstrap.glob("*.tf")), bootstrap / "tests/fixture.tftest.hcl", bootstrap / ".terraform.lock.hcl"]
    current = {str(p.relative_to(bootstrap)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    assert current == plan["source_sha256"], "regenerate the bootstrap fixture (tests/README.md)"


@pytest.mark.p0
def test_bootstrap_plan_matches_its_source(repo_root: Path) -> None:
    _assert_current_source(_plan(repo_root), repo_root / "infra/bootstrap")


@pytest.mark.p1
@pytest.mark.parametrize("name", ["identities.tf", "extra.tf"])
def test_source_binding_rejects_an_edit(repo_root: Path, tmp_path: Path, name: str) -> None:
    bootstrap = tmp_path / "bootstrap"
    shutil.copytree(repo_root / "infra/bootstrap", bootstrap, ignore=shutil.ignore_patterns(".terraform", "*.tfstate*"))
    with (bootstrap / name).open("a") as source:
        source.write("\n# edited\n")
    with pytest.raises(AssertionError):
        _assert_current_source(_plan(repo_root), bootstrap)


# --- P1-009: the layers never share tags ----------------------------------------


def _source(repo_root: Path, layer: str) -> str:
    return "\n".join(p.read_text() for p in sorted((repo_root / "infra" / layer).glob("*.tf")))


def _default_tags(source: str) -> str:
    return "".join(re.findall(r"default_tags\s*\{\s*tags\s*=\s*\{([^}]*)\}", source))


def _resource_tag_keys(plan: dict) -> set[str]:
    return {
        key
        for resource in _managed(plan).values()
        for field in ("tags", "tags_all")
        for key in (resource["change"]["after"] or {}).get(field) or {}
    }


def _assert_estate_has_no_layer_tag(plan: dict, source: str) -> None:
    assert "recoverable:layer" not in _resource_tag_keys(plan)
    assert "recoverable:layer" not in source


def _assert_bootstrap_has_no_demo_tag(plan: dict, source: str) -> None:
    # Policy conditions name the demo tag; only tags themselves are checked.
    assert "recoverable:demo" not in _resource_tag_keys(plan)
    defaults = _default_tags(source)
    assert re.search(r'"recoverable:layer"\s*=\s*"bootstrap"', defaults)
    assert "recoverable:demo" not in defaults
    for address, resource in _managed(plan).items():
        tags = (resource["change"]["after"] or {}).get("tags") or {}
        assert tags.get("recoverable:layer", "bootstrap") == "bootstrap", address
    for block in re.findall(r"\btags\s*=\s*\{([^}]*)\}", source):
        assert "recoverable:demo" not in block


@pytest.mark.p1
@pytest.mark.covers("1.1:AC-3", "1.5:AC-1", "1.5:AC-5")
def test_estate_never_carries_the_bootstrap_layer_tag(repo_root: Path) -> None:
    _assert_estate_has_no_layer_tag(_plan(repo_root, "estate"), _source(repo_root, "estate"))


@pytest.mark.p1
@pytest.mark.covers("1.5:AC-1", "1.5:AC-5")
def test_bootstrap_never_carries_the_demo_tag(repo_root: Path) -> None:
    _assert_bootstrap_has_no_demo_tag(_plan(repo_root), _source(repo_root, "bootstrap"))


@pytest.mark.p1
def test_layer_tag_checks_reject_a_crossed_tag(repo_root: Path) -> None:
    estate, bootstrap = _plan(repo_root, "estate"), _plan(repo_root)
    _after(estate, "aws_ecs_service.api")["tags"]["recoverable:layer"] = "bootstrap"
    _after(bootstrap, "aws_iam_role.check")["tags"] = {"recoverable:demo": "true"}

    with pytest.raises(AssertionError):
        _assert_estate_has_no_layer_tag(estate, _source(repo_root, "estate"))
    with pytest.raises(AssertionError):
        _assert_bootstrap_has_no_demo_tag(bootstrap, _source(repo_root, "bootstrap"))
    crossed = _source(repo_root, "bootstrap").replace(
        '"recoverable:layer" = "bootstrap" }', '"recoverable:demo" = "true" }'
    )
    with pytest.raises(AssertionError):
        _assert_bootstrap_has_no_demo_tag(_plan(repo_root), crossed)


# --- Budget, index and OIDC provider --------------------------------------------


@pytest.mark.p1
def test_budget_alerts_on_forecast_and_actual_spend(repo_root: Path) -> None:
    budget = _after(_plan(repo_root), "aws_budgets_budget.monthly")

    assert (budget["limit_amount"], budget["limit_unit"], budget["time_unit"]) == ("50", "USD", "MONTHLY")
    assert budget["cost_filter"] == []
    assert sorted((n["notification_type"], n["threshold"]) for n in budget["notification"]) == [
        ("ACTUAL", 100),
        ("FORECASTED", 80),
    ]
    assert {n["subscriber_email_addresses"] for n in budget["notification"]} == {"[REDACTED]"}
    variable = re.search(r'variable "budget_email" \{(.*?)\n\}', _source(repo_root, "bootstrap"), re.DOTALL)
    assert re.search(r"sensitive\s*=\s*true", variable[1]) and "default" not in variable[1]


@pytest.mark.p1
@pytest.mark.covers("1.5:AC-3")
def test_resource_explorer_index_has_a_default_view_with_tags(repo_root: Path) -> None:
    plan = _plan(repo_root)

    assert _after(plan, "aws_resourceexplorer2_index.local")["type"] == "LOCAL"
    view = _after(plan, "aws_resourceexplorer2_view.default")
    assert view["default_view"] is True
    assert view["included_property"] == [{"name": "tags"}]


@pytest.mark.p1
def test_the_shared_oidc_provider_is_only_read(repo_root: Path) -> None:
    source = _source(repo_root, "bootstrap")

    assert 'data "aws_iam_openid_connect_provider" "github"' in source
    assert 'resource "aws_iam_openid_connect_provider"' not in source
    assert not re.search(r"^import\s*\{", source, re.MULTILINE)
