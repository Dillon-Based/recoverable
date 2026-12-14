"""Every fault-target task registers as an SSM managed instance tagged with its `ECS_TASK_ARN`
(story 1.2 AC-2, static half).

FIS resolves `aws:ecs:task` targets through that tag, so a task definition that loses the sidecar,
a sidecar script that stops tagging, or a task role that cannot create the activation leaves a
Component that no Experiment can reach. Reads the Terraform and the script as text and runs
nothing; that the registered instances really appear is the live half (`make test-live`).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_estate_terraform import _blocks

pytestmark = pytest.mark.p1

FAULT_TARGETS = ("api", "payments_svc", "ledger_svc", "card_network")


@pytest.fixture
def blocks(repo_root: Path) -> dict[str, str]:
    estate = repo_root / "infra/estate"
    return _blocks("\n".join(p.read_text() for p in sorted(estate.glob("*.tf"))))


@pytest.fixture
def script(repo_root: Path) -> str:
    return (repo_root / "infra/estate/fis-ssm-sidecar.sh").read_text()


@pytest.mark.parametrize("target", FAULT_TARGETS)
def test_task_definition_runs_the_sidecar_with_fault_injection_enabled(blocks, target: str) -> None:
    task = blocks[f"aws_ecs_task_definition.{target}"]

    assert "merge(local.fis_sidecar," in task
    assert re.search(r"^\s*enable_fault_injection\s*=\s*true\s*$", task, re.MULTILINE)
    assert re.search(r'^\s*pid_mode\s*=\s*"task"\s*$', task, re.MULTILINE)


def test_sidecar_container_passes_the_managed_instance_role_to_the_script(blocks) -> None:
    sidecar = blocks["local.fis_sidecar"]

    assert re.search(
        r'command\s*=\s*\["/bin/bash",\s*"-c",\s*file\("\$\{path\.module\}/fis-ssm-sidecar\.sh"\)\]', sidecar
    )
    assert re.search(
        r'name\s*=\s*"MANAGED_INSTANCE_ROLE_NAME",\s*value\s*=\s*aws_iam_role\.fis_managed_instance\.name', sidecar
    )
    assert re.search(r"essential\s*=\s*false", sidecar)  # the sidecar never takes the service down with it


def test_managed_instance_role_is_assumed_by_ssm(blocks) -> None:
    role = blocks["aws_iam_role.fis_managed_instance"]

    assert '"ssm.amazonaws.com"' in role
    assert "AmazonSSMManagedInstanceCore" in blocks["aws_iam_role_policy_attachment.fis_managed_instance_core"]


@pytest.mark.parametrize("target", FAULT_TARGETS)
def test_task_role_may_create_the_tagged_activation(blocks, target: str) -> None:
    attachment = blocks[f"aws_iam_role_policy_attachment.{target}_fis_sidecar"]
    policy = blocks["aws_iam_policy.fis_sidecar"]

    assert f"aws_iam_role.{target}_task.name" in attachment
    assert "aws_iam_policy.fis_sidecar.arn" in attachment
    for action in ("ssm:CreateActivation", "ssm:AddTagsToResource", "ssm:DeregisterManagedInstance"):
        assert f'"{action}"' in policy
    assert re.search(
        r'"iam:PassRole"\s*Resource\s*=\s*aws_iam_role\.fis_managed_instance\.arn', " ".join(policy.split())
    )


def test_script_reads_the_task_arn_from_the_task_metadata(script: str) -> None:
    assert "${ECS_CONTAINER_METADATA_URI_V4}/task" in script
    assert re.search(r"ECS_TASK_ARN=\$\(echo \$TASK_METADATA \| jq -e -r '\.TaskARN'\)", script)


def test_script_tags_the_activation_with_the_task_arn_before_registering(script: str) -> None:
    activation = re.search(r"aws ssm create-activation(?:.|\n)*?--region \$ECS_TASK_REGION\)", script)

    assert activation, "no `aws ssm create-activation` call"
    assert "Key=ECS_TASK_ARN,Value=$ECS_TASK_ARN" in activation[0]
    assert "--iam-role $MANAGED_INSTANCE_ROLE_NAME" in activation[0]
    register = script.index("amazon-ssm-agent -register")
    assert activation.end() < register  # the tag is on the activation the agent registers with


def test_script_fails_closed_without_a_valid_task_arn(script: str) -> None:
    validation = script.index("ECS_TASK_ARN_REGEX")
    assert validation < script.index("aws ssm create-activation")
    assert "exit 1" in script[validation : script.index("aws ssm create-activation")]
