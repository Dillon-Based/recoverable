"""Static checks on infra/estate: the planted payments-svc -> postgres coupling
stays hidden (story 2 acceptance criterion 3)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

POSTGRES_REFERENCES = ("aws_db_instance.postgres", "aws_security_group.postgres", "aws_ssm_parameter.database_url")


def _blocks(text: str) -> dict[str, str]:
    """Top-level `resource`/`data` blocks keyed by `type.name`, plus each `locals` entry."""
    blocks: dict[str, str] = {}
    for match in re.finditer(r'^(resource|data|locals)\b([^{\n]*)\{', text, re.MULTILINE):
        depth, end = 0, match.end() - 1
        for end in range(match.end() - 1, len(text)):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            if depth == 0:
                break
        body = text[match.end():end]
        if match.group(1) == "locals":
            for entry in re.finditer(r"^  (\w+)\s*=", body, re.MULTILINE):
                rest = body[entry.start():]
                nxt = re.search(r"^  \w+\s*=", rest[1:], re.MULTILINE)
                blocks[f"local.{entry.group(1)}"] = rest[: nxt.start() + 1 if nxt else None]
        else:
            labels = re.findall(r'"([^"]+)"', match.group(2))
            prefix = "data." if match.group(1) == "data" else ""
            blocks[prefix + ".".join(labels)] = body
    return blocks


def _closure(blocks: dict[str, str], roots: list[str]) -> set[str]:
    """Every block reachable from roots by Terraform references."""
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        name = stack.pop()
        if name in seen or name not in blocks:
            continue
        seen.add(name)
        stack.extend(other for other in blocks if other not in seen and re.search(
            rf"\b{re.escape(other)}\b", blocks[name]))
    return seen


@pytest.mark.p1
def test_no_payments_svc_resource_references_postgres(repo_root: Path) -> None:
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra" / "estate").glob("*.tf")))
    blocks = _blocks(text)
    roots = [name for name in blocks if "payments_svc" in name]
    assert "aws_ecs_task_definition.payments_svc" in roots

    reachable = _closure(blocks, roots)

    leaks = sorted(name for name in reachable for ref in POSTGRES_REFERENCES if ref in blocks[name])
    assert leaks == []
    assert not any(name in reachable for name in POSTGRES_REFERENCES)


@pytest.mark.p1
def test_ledger_svc_does_reference_postgres_by_terraform(repo_root: Path) -> None:
    """Control: the declared path is wired by reference, so the check above can fail."""
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra" / "estate").glob("*.tf")))
    blocks = _blocks(text)

    reachable = _closure(blocks, ["aws_ecs_task_definition.ledger_svc"])

    assert "aws_ssm_parameter.database_url" in reachable
    assert "aws_db_instance.postgres" in reachable


def _assert_estate_plan(plan: dict) -> None:
    resources = {r["address"]: r for r in plan["resource_changes"] if r["mode"] == "managed"}
    components = {
        "aws_ecs_service.api": "api", "aws_ecs_task_definition.api": "api",
        "aws_security_group.api": "api", "aws_lb_target_group.api": "api", "aws_ecr_repository.api": "api",
        "aws_db_instance.postgres": "postgres", "aws_db_subnet_group.postgres": "postgres",
        "aws_security_group.postgres": "postgres", "aws_ssm_parameter.database_url": "postgres",
        "aws_elasticache_cluster.redis": "redis", "aws_elasticache_subnet_group.redis": "redis",
        "aws_security_group.redis": "redis",
    }
    for name in ("payments_svc", "ledger_svc"):
        for kind in ("aws_ecs_service", "aws_ecs_task_definition", "aws_security_group",
                     "aws_ecr_repository", "aws_service_discovery_service"):
            components[f"{kind}.{name}"] = name.replace("_", "-")
    for kind in ("aws_ecs_service", "aws_ecs_task_definition", "aws_security_group",
                 "aws_ecr_repository", "aws_service_discovery_service"):
        components[f"{kind}.card_network"] = "card-network"
    components["aws_ssm_parameter.card_network_mode"] = "card-network"
    assert components.keys() <= resources.keys()
    assert resources["aws_ecs_service.card_network"]["change"]["after"]["desired_count"] == 1
    assert resources["aws_ecs_service.card_network"]["change"]["after"]["tags"]["recoverable:third-party"] == "true"
    for address, resource in resources.items():
        if resource["type"] in plan["taggable_types"]:
            tags = resource["change"]["after"].get("tags") or {}
            assert tags.get("recoverable:component", "_platform") == components.get(address, "_platform"), address
    assert resources["aws_ecs_service.api"]["change"]["after"]["tags"]["recoverable:entry-point"] == "true"
    for service in ("api", "payments_svc", "ledger_svc"):
        assert resources[f"aws_ecs_service.{service}"]["change"]["after"]["desired_count"] == 2
    assert resources["aws_db_instance.postgres"]["change"]["after"]["multi_az"] is True
    for service in ("payments_svc", "ledger_svc"):
        dns = resources[f"aws_service_discovery_service.{service}"]["change"]["after"]["dns_config"]
        assert dns[0]["dns_records"][0]["ttl"] == 5
    output = plan["output_changes"]["data_peer_components"]
    assert [item["component"] for item in output["after"]] == ["postgres", "redis"]
    assert all(item["address"] for item in output["after_unknown"])


def _assert_current_source(plan: dict, estate: Path) -> None:
    import hashlib
    files = sorted(estate.glob("*.tf")) + [estate / "fis-ssm-sidecar.sh", estate / "tests/fixture.tftest.hcl", estate / ".terraform.lock.hcl"]
    assert {str(p.relative_to(estate)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files} == plan["source_sha256"]


def _assert_endpoint_expressions(text: str) -> None:
    blocks = _blocks(text)
    assert re.search(r'"PAYMENTS_URL"\s*,\s*value\s*=\s*local\.payments_svc_url', blocks["aws_ecs_task_definition.api"])
    assert re.search(r'"LEDGER_URL"\s*,\s*value\s*=\s*local\.ledger_svc_url', blocks["aws_ecs_task_definition.payments_svc"])
    assert re.search(r'"REDIS_HOST"\s*,\s*value\s*=\s*aws_elasticache_cluster\.redis\.cache_nodes\[0\]\.address', blocks["aws_ecs_task_definition.payments_svc"])
    assert re.search(r'"DATABASE_URL"\s*,\s*valueFrom\s*=\s*aws_ssm_parameter\.database_url\.arn', blocks["aws_ecs_task_definition.ledger_svc"])
    assert '${aws_db_instance.postgres.address}' in blocks["aws_ssm_parameter.database_url"]
    for name in ("payments_svc", "ledger_svc"):
        expression = blocks[f"local.{name}_url"]
        assert f'${{aws_service_discovery_service.{name}.name}}' in expression
        assert '${aws_service_discovery_private_dns_namespace.demo.name}' in expression
    assert re.search(r'address\s*=\s*aws_db_instance\.postgres\.address,\s*component\s*=\s*"postgres"', text)
    assert re.search(r'address\s*=\s*aws_elasticache_cluster\.redis\.cache_nodes\[0\]\.address,\s*component\s*=\s*"redis"', text)


@pytest.mark.p1
def test_empty_state_plan_and_configuration(repo_root: Path) -> None:
    import json
    estate = repo_root / "infra/estate"
    plan = json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())
    _assert_current_source(plan, estate)
    _assert_estate_plan(plan)
    main = (estate / "main.tf").read_text()
    assert re.search(r'default_tags\s*\{\s*tags\s*=\s*\{[^}]*"recoverable:component"\s*=\s*"_platform"', main)
    _assert_endpoint_expressions("\n".join(p.read_text() for p in sorted(estate.glob("*.tf"))))


@pytest.mark.p1
@pytest.mark.parametrize("address,field,value", [
    ("aws_ecs_service.api", "desired_count", 1),
    ("aws_db_instance.postgres", "multi_az", False),
    ("aws_ecs_service.api", "tags", {"recoverable:component": "api"}),
    ("aws_ecs_service.payments_svc", "tags", {}),
])
def test_plan_checks_reject_regressions(repo_root: Path, address: str, field: str, value: object) -> None:
    import json
    plan = json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())
    resource = next(r for r in plan["resource_changes"] if r["address"] == address)
    resource["change"]["after"][field] = value
    with pytest.raises((AssertionError, KeyError)):
        _assert_estate_plan(plan)


@pytest.mark.p1
@pytest.mark.parametrize("old,new", [
    ("local.payments_svc_url", '"http://literal"'),
    ("local.ledger_svc_url", '"http://literal"'),
    ("aws_elasticache_cluster.redis.cache_nodes[0].address", '"literal"'),
    ("aws_ssm_parameter.database_url.arn", '"literal"'),
    ("${aws_db_instance.postgres.address}", "literal"),
])
def test_endpoint_checks_reject_literal_source(repo_root: Path, old: str, new: str) -> None:
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra/estate").glob("*.tf")))
    assert old in text
    with pytest.raises(AssertionError):
        _assert_endpoint_expressions(text.replace(old, new))


@pytest.mark.p1
def test_source_binding_rejects_mutation(repo_root: Path, tmp_path: Path) -> None:
    import json
    import shutil
    estate = tmp_path / "estate"
    shutil.copytree(repo_root / "infra/estate", estate, ignore=shutil.ignore_patterns(".terraform"))
    plan = json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())
    (estate / "main.tf").write_text((estate / "main.tf").read_text().replace("desired_count                     = 2", "desired_count                     = 1"))
    with pytest.raises(AssertionError):
        _assert_current_source(plan, estate)


@pytest.mark.p2
def test_fis_spike_blackholes_only_redis_egress_on_demo_tagged_payments_tasks(repo_root: Path) -> None:
    text = (repo_root / "infra" / "estate" / "fis_spike.tf").read_text()
    template = _blocks(text)["aws_fis_experiment_template.redis_blackhole_spike"]

    pair = r'\s*\{\s*key\s*=\s*"([^"]+)"\s*value\s*=\s*"([^"]+)"'
    parameters = dict(re.findall("parameter" + pair, template))
    tags = dict(re.findall("resource_tag" + pair, template))

    assert tags == {"recoverable:demo": "true", "recoverable:component": "payments-svc"}
    assert parameters["port"] == "6379"
    assert parameters["trafficType"] == "egress"
    assert re.findall(r'action_id\s*=\s*"([^"]+)"', template) == ["aws:ecs:task-network-blackhole-port"]


def test_api_ledger_wiring(repo_root: Path) -> None:
    estate = repo_root / "infra/estate"
    api = _blocks((estate / "main.tf").read_text())["aws_ecs_task_definition.api"]
    ledger_sg = _blocks((estate / "payments.tf").read_text())["aws_security_group.ledger_svc"]
    assert re.search(r'name\s*=\s*"LEDGER_URL"\s*,\s*value\s*=\s*local\.ledger_svc_url', api)
    assert "aws_security_group.api.id" in ledger_sg
    assert "aws_security_group.payments_svc.id" in ledger_sg


def test_card_network_access_and_wiring(repo_root: Path) -> None:
    text = (repo_root / "infra/estate/payments.tf").read_text()
    blocks = _blocks(text)
    policy = blocks["data.aws_iam_policy_document.card_network_switch"]
    assert 'actions   = ["ssm:GetParameter"]' in policy
    assert 'resources = [aws_ssm_parameter.card_network_mode.arn]' in policy
    task = blocks["aws_ecs_task_definition.payments_svc"]
    assert 'aws_service_discovery_service.card_network.name' in task
    sg = blocks["aws_security_group.card_network"]
    assert 'security_groups = [aws_security_group.payments_svc.id]' in sg
