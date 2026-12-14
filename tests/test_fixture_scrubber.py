"""Terraform fixture scrubbing stays pure and follows sensitivity metadata."""

import copy
import json

import pytest

from recoverable.core.fixture_scrubber import REDACTED, scrub_terraform_json


@pytest.mark.p1
@pytest.mark.covers("1.13:AC-1")
def test_plan_scrubs_nested_masks_passwords_and_copies_without_mutation() -> None:
    secret = "secret-value"
    document = {
        "planned_values": {
            "root_module": {
                "resources": [
                    {
                        "type": "example",
                        "values": {"nested": [{"token": secret, "safe": "ok"}], "count": 67891},
                        "sensitive_values": {"nested": [{"token": True}], "count": True},
                    },
                    {"type": "random_password", "values": {"result": "generated-pass", "length": 24}},
                ]
            }
        },
        "resource_changes": [{"type": "random_password", "change": {"after": {"result": "other-pass"}}}],
        "outputs": {"dsn": {"value": "postgres://secret-value@host", "sensitive": True}},
        "copy-secret-value": "secret-value / 67891 / generated-pass / other-pass",
        "copy_number": 67891,
        "arn:aws:iam::123456789012:role/example": "123456789012",
        "timestamp": 1733572800000,
        "numeric_account": 123456789012,
    }
    original = copy.deepcopy(document)
    result = scrub_terraform_json(document)
    serialized = json.dumps(result)
    assert document == original
    for secret_value in (secret, "67891", "generated-pass", "other-pass", "123456789012"):
        assert secret_value not in serialized
    assert result["planned_values"]["root_module"]["resources"][0]["values"]["nested"][0]["safe"] == "ok"
    assert result["copy_number"] == REDACTED
    assert result["timestamp"] == 1733572800000
    assert result["numeric_account"] == "000000000000"
    assert "arn:aws:iam::000000000000:role/example" in result


@pytest.mark.p1
@pytest.mark.covers("1.13:AC-1")
def test_state_paths_outputs_and_key_collisions() -> None:
    document = {
        "resources": [
            {
                "type": "example",
                "instances": [
                    {
                        "attributes": {"nested": [{"password": "hidden"}], "safe": "kept"},
                        "sensitive_attributes": [["nested", 0, "password"]],
                    }
                ],
            }
        ],
        "outputs": {"x": {"value": "output-secret", "sensitive": True}},
        "hidden": 1,
        REDACTED: 2,
    }
    result = scrub_terraform_json(document)
    assert result["resources"][0]["instances"][0]["attributes"] == {"nested": [{"password": REDACTED}], "safe": "kept"}
    assert result[REDACTED] == 1
    assert result[REDACTED + "#2"] == 2
    assert "output-secret" not in json.dumps(result)


@pytest.mark.p1
@pytest.mark.covers("1.13:AC-1")
def test_sensitive_object_keys_are_redacted_in_copies() -> None:
    document = {
        "outputs": {"x": {"value": {"private-key-name": "value"}, "sensitive": True}},
        "copy-private-key-name": "contains private-key-name",
    }
    result = scrub_terraform_json(document)
    assert "private-key-name" not in json.dumps(result)
    assert result["copy-[REDACTED]"] == "contains [REDACTED]"


@pytest.mark.p1
def test_plan_fixture_script_drops_the_caller_and_keeps_words_intact(repo_root, tmp_path):
    import json
    import subprocess
    import sys

    parameter = {"type": "String", "value": "ok", "name": "/mode"}
    raw = {
        "prior_state": {"values": {"arn": "arn:aws:sts::123456789012:assumed-role/Me/session"}},
        "planned_values": {
            "root_module": {
                "resources": [
                    {"type": "aws_ssm_parameter", "values": dict(parameter), "sensitive_values": {"value": True}},
                ]
            }
        },
        "resource_changes": [
            {"type": "aws_ssm_parameter", "change": {"after": dict(parameter), "after_sensitive": {"value": True}}},
        ],
        "configuration": {"revoke_token": "arn:aws:ssm:us-east-1:123456789012:parameter/x"},
    }
    source, fixture = tmp_path / "raw.json", tmp_path / "plan.json"
    source.write_text(json.dumps(raw))

    subprocess.run(
        [sys.executable, str(repo_root / "scripts/scrub-plan-fixture.py"), str(source), str(fixture)], check=True
    )

    scrubbed = json.loads(fixture.read_text())
    assert "prior_state" not in scrubbed
    assert scrubbed["configuration"] == {"revoke_token": "arn:aws:ssm:us-east-1:000000000000:parameter/x"}
    assert scrubbed["planned_values"]["root_module"]["resources"][0]["values"]["value"] == "[REDACTED]"
    assert scrubbed["resource_changes"][0]["change"]["after"]["value"] == "[REDACTED]"
