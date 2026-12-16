"""Static checks on infra/estate: the planted payments-svc -> postgres coupling
stays hidden (story 2 acceptance criterion 3)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest

POSTGRES_REFERENCES = ("aws_db_instance.postgres", "aws_security_group.postgres", "aws_ssm_parameter.database_url")
COMMENT_OR_STRING = re.compile(r'("(?:\\.|[^"\\])*")|/\*[\s\S]*?\*/|(?:#|//)[^\n]*')


def _blocks(text: str) -> dict[str, str]:
    """Scan estate resource and data blocks and local bindings in their source form."""
    # Count structural braces while keeping source offsets and interpolation text.
    structure = COMMENT_OR_STRING.sub(
        lambda match: match[0].replace("{", " ").replace("}", " ") if match[1] else re.sub(r"[^\n]", " ", match[0]),
        text,
    )
    blocks: dict[str, str] = {}
    for match in re.finditer(r"^(resource|data|locals)\b([^{\n]*)\{", structure, re.MULTILINE):
        start = match.end() - 1
        depth = 0
        for end in range(start, len(structure)):
            depth += {"{": 1, "}": -1}.get(structure[end], 0)
            if depth == 0:
                break
        body = text[match.end() : end]
        if match.group(1) == "locals":
            entries = list(re.finditer(r"^  (\w+)\s*=", structure[match.end() : end], re.MULTILINE))
            ends = [entry.start() for entry in entries[1:]] + [len(body)]
            for entry, entry_end in zip(entries, ends, strict=True):
                blocks[f"local.{entry.group(1)}"] = body[entry.start() : entry_end]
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
        stack.extend(
            other for other in blocks if other not in seen and re.search(rf"\b{re.escape(other)}\b", blocks[name])
        )
    return seen


@pytest.mark.p1
@pytest.mark.covers("1.2:AC-3")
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
@pytest.mark.covers("1.2:AC-1", "1.2:AC-3")
def test_ledger_svc_does_reference_postgres_by_terraform(repo_root: Path) -> None:
    """Control: the declared path is wired by reference, so the check above can fail."""
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra" / "estate").glob("*.tf")))
    blocks = _blocks(text)

    reachable = _closure(blocks, ["aws_ecs_task_definition.ledger_svc"])

    assert "aws_ssm_parameter.database_url" in reachable
    assert "aws_db_instance.postgres" in reachable


@pytest.mark.parametrize(
    ("header_comment", "decoy"),
    [
        ("", "# }"),
        ("", "// }"),
        ("", "/* } */"),
        ("", 'family = "task }"'),
        (" /* { */", ""),
    ],
)
@pytest.mark.covers("1.2:AC-3")
def test_block_braces_in_comments_and_strings_do_not_hide_references(header_comment: str, decoy: str) -> None:
    blocks = _blocks(f'''
resource "aws_ecs_task_definition" "payments_svc"{header_comment} {{
  {decoy}
  container_definitions = aws_ssm_parameter.database_url.arn
}}
resource "aws_ssm_parameter" "database_url" {{
  value = "postgres://${{aws_db_instance.postgres.address}}"
}}
''')

    reachable = _closure(blocks, ["aws_ecs_task_definition.payments_svc"])

    assert "aws_ssm_parameter.database_url" in reachable
    assert 'resource "aws_ssm_parameter"' not in blocks["aws_ecs_task_definition.payments_svc"]
    assert "aws_db_instance.postgres.address" in blocks["aws_ssm_parameter.database_url"]


def test_local_reference_survives_a_commented_assignment() -> None:
    blocks = _blocks("""
locals {
  endpoints = [
/*
  decoy = "}"
*/
    aws_ssm_parameter.database_url.arn,
  ]
}
resource "aws_ssm_parameter" "database_url" {}
""")

    assert "aws_ssm_parameter.database_url" in _closure(blocks, ["local.endpoints"])


def _assert_estate_plan(plan: dict) -> None:
    resources = {r["address"]: r for r in plan["resource_changes"] if r["mode"] == "managed"}
    components = {
        "aws_ecs_service.api": "api",
        "aws_ecs_task_definition.api": "api",
        "aws_security_group.api": "api",
        "aws_lb_target_group.api": "api",
        "aws_ecr_repository.api": "api",
        "aws_db_instance.postgres": "postgres",
        "aws_db_subnet_group.postgres": "postgres",
        "aws_security_group.postgres": "postgres",
        "aws_ssm_parameter.database_url": "postgres",
        "aws_elasticache_cluster.redis": "redis",
        "aws_elasticache_subnet_group.redis": "redis",
        "aws_security_group.redis": "redis",
    }
    for name in ("payments_svc", "ledger_svc"):
        for kind in (
            "aws_ecs_service",
            "aws_ecs_task_definition",
            "aws_security_group",
            "aws_ecr_repository",
            "aws_service_discovery_service",
        ):
            components[f"{kind}.{name}"] = name.replace("_", "-")
    for kind in (
        "aws_ecs_service",
        "aws_ecs_task_definition",
        "aws_security_group",
        "aws_ecr_repository",
        "aws_service_discovery_service",
    ):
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
    # One entry per peer, each address known only after apply.
    assert output["after_unknown"] == [{"address": True}, {"address": True}]


def _assert_current_source(plan: dict, estate: Path) -> None:
    import hashlib

    files = [
        *sorted(estate.glob("*.tf")),
        estate / "fis-ssm-sidecar.sh",
        estate / "tests/fixture.tftest.hcl",
        estate / ".terraform.lock.hcl",
    ]
    assert {str(p.relative_to(estate)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files} == plan[
        "source_sha256"
    ]


def _service_url(name: str) -> str:
    return (
        f'"http://${{aws_service_discovery_service.{name}.name}}'
        '.${aws_service_discovery_private_dns_namespace.demo.name}:${local.service_port}"'
    )


def _assert_service_url(block: str, variable: str, service: str) -> None:
    assert re.search(rf'"{variable}"\s*,\s*value\s*=\s*{re.escape(_service_url(service))}', block)


def _assert_endpoint_expressions(text: str) -> None:
    blocks = _blocks(text)
    _assert_service_url(blocks["aws_ecs_task_definition.api"], "PAYMENTS_URL", "payments_svc")
    _assert_service_url(blocks["aws_ecs_task_definition.api"], "LEDGER_URL", "ledger_svc")
    _assert_service_url(blocks["aws_ecs_task_definition.payments_svc"], "LEDGER_URL", "ledger_svc")
    assert re.search(
        r'"REDIS_HOST"\s*,\s*value\s*=\s*aws_elasticache_cluster\.redis\.cache_nodes\[0\]\.address',
        blocks["aws_ecs_task_definition.payments_svc"],
    )
    assert re.search(
        r'"DATABASE_URL"\s*,\s*valueFrom\s*=\s*aws_ssm_parameter\.database_url\.arn',
        blocks["aws_ecs_task_definition.ledger_svc"],
    )
    assert "${aws_db_instance.postgres.address}" in blocks["aws_ssm_parameter.database_url"]
    assert re.search(r'address\s*=\s*aws_db_instance\.postgres\.address,\s*component\s*=\s*"postgres"', text)
    assert re.search(
        r'address\s*=\s*aws_elasticache_cluster\.redis\.cache_nodes\[0\]\.address,\s*component\s*=\s*"redis"', text
    )


@pytest.fixture
def empty_plan(repo_root: Path) -> dict:
    """The committed empty-state plan."""
    import json

    return json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())


# 5.3:AC-1 ("pytest and terraform validate pass") is established by no single assertion; it stays
# on the fixture-freshness test, as it was on the combined test, until the trace places it.
@pytest.mark.p1
@pytest.mark.covers("1.14:AC-1", "5.3:AC-1", "5.3:AC-2")
def test_the_plan_fixture_matches_the_estate_source(repo_root: Path, empty_plan: dict) -> None:
    _assert_current_source(empty_plan, repo_root / "infra/estate")


@pytest.mark.p1
@pytest.mark.covers("1.7:AC-3", "1.9:AC-2", "1.14:AC-1", "1.14:AC-3")
def test_the_plan_tags_counts_and_peers(empty_plan: dict) -> None:
    _assert_estate_plan(empty_plan)


@pytest.mark.p1
@pytest.mark.covers("1.14:AC-1")
def test_unowned_resources_default_to_platform(repo_root: Path) -> None:
    main = (repo_root / "infra/estate/main.tf").read_text()
    assert re.search(r'default_tags\s*\{\s*tags\s*=\s*\{[^}]*"recoverable:component"\s*=\s*"_platform"', main)


@pytest.mark.p1
@pytest.mark.covers("1.7:AC-3", "1.9:AC-2", "1.14:AC-1")
def test_endpoints_are_reference_wired(repo_root: Path) -> None:
    _assert_endpoint_expressions("\n".join(p.read_text() for p in sorted((repo_root / "infra/estate").glob("*.tf"))))


@pytest.mark.p1
@pytest.mark.parametrize(
    ("address", "field", "value"),
    [
        ("aws_ecs_service.api", "desired_count", 1),
        ("aws_db_instance.postgres", "multi_az", False),
        ("aws_ecs_service.api", "tags", {"recoverable:component": "api"}),
        ("aws_ecs_service.payments_svc", "tags", {}),
    ],
)
@pytest.mark.covers("1.14:AC-1")
def test_plan_checks_reject_regressions(repo_root: Path, address: str, field: str, value: object) -> None:
    import json

    plan = json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())
    resource = next(r for r in plan["resource_changes"] if r["address"] == address)
    resource["change"]["after"][field] = value
    with pytest.raises((AssertionError, KeyError)):
        _assert_estate_plan(plan)


@pytest.mark.p1
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("${aws_service_discovery_service.payments_svc.name}", "literal"),
        ("${aws_service_discovery_service.ledger_svc.name}", "literal"),
        ("aws_elasticache_cluster.redis.cache_nodes[0].address", '"literal"'),
        ("aws_ssm_parameter.database_url.arn", '"literal"'),
        ("${aws_db_instance.postgres.address}", "literal"),
    ],
)
@pytest.mark.covers("1.14:AC-1")
def test_endpoint_checks_reject_literal_source(repo_root: Path, old: str, new: str) -> None:
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra/estate").glob("*.tf")))
    assert old in text
    with pytest.raises(AssertionError):
        _assert_endpoint_expressions(text.replace(old, new))


@pytest.mark.p1
@pytest.mark.covers("1.14:AC-1")
def test_source_binding_rejects_mutation(repo_root: Path, tmp_path: Path) -> None:
    import json
    import shutil

    estate = tmp_path / "estate"
    shutil.copytree(repo_root / "infra/estate", estate, ignore=shutil.ignore_patterns(".terraform"))
    plan = json.loads((repo_root / "tests/fixtures/estate/empty-plan.json").read_text())
    (estate / "main.tf").write_text(
        (estate / "main.tf")
        .read_text()
        .replace("desired_count                     = 2", "desired_count                     = 1")
    )
    with pytest.raises(AssertionError):
        _assert_current_source(plan, estate)


@pytest.mark.p2
def test_redis_experiment_blackholes_only_redis_egress_on_demo_tagged_payments_tasks(repo_root: Path) -> None:
    text = (repo_root / "infra" / "estate" / "fis_experiments.tf").read_text()
    template = _blocks(text)["aws_fis_experiment_template.redis"]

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
    _assert_service_url(api, "LEDGER_URL", "ledger_svc")
    assert "aws_security_group.api.id" in ledger_sg
    assert "aws_security_group.payments_svc.id" in ledger_sg


def test_targeted_ledger_svc_apply_builds_its_internet_route(repo_root: Path) -> None:
    """`make demo-up` applies the ledger service with -target before the full apply, so its
    closure must hold the internet gateway: tasks in public subnets pull secrets over it."""
    estate = repo_root / "infra/estate"
    blocks: dict[str, str] = {}
    for path in estate.glob("*.tf"):
        blocks |= _blocks(path.read_text())
    closure = _closure(blocks, ["aws_ecs_service.ledger_svc"])
    assert {"aws_route_table.public", "aws_internet_gateway.demo"} <= closure


def _components_behind_locals(
    start: list[str], blocks: dict[str, str], owners: dict[str, str], named: Callable[[str], list[str]]
) -> set[str]:
    """The Components a chain of locals reaches, walked from the locals in `start`."""
    stack, seen, hidden = list(start), set(), set()
    while stack:
        local = stack.pop()
        if local in seen:
            continue
        seen.add(local)
        for name in named(blocks[local]):
            if name.startswith("local."):
                stack.append(name)
            elif name in owners:
                hidden.add(owners[name])
    return hidden


def _components_only_through_a_local(text: str) -> list[str]:
    """`block -> component` for each Component that an ECS task definition or service
    reaches through a local and never names itself. Plan JSON does not resolve locals,
    so Discovery would lose that Declared Dependency (AD-14)."""
    # Neither a comment nor `depends_on` is a reference the adapter reads.
    code = re.sub(r'("(?:\\.|[^"\\\n])*")|(?:#|//)[^\n]*', lambda m: m[1] or "", text)
    code = re.sub(r"\bdepends_on\s*=\s*\[(?:[^\[\]]|\[[^\[\]]*\])*\]", "", code)
    blocks = _blocks(code)
    tag = re.compile(r'"recoverable:component"\s*=\s*"([^"]+)"')
    owners = {
        name: match.group(1)
        for name, body in blocks.items()
        if not name.startswith("local.") and (match := tag.search(body))
    }

    def named(body: str) -> list[str]:
        return [other for other in blocks if re.search(rf"(?<![\w.]){re.escape(other)}(?![\w-])", body)]

    found: list[str] = []
    for caller, body in blocks.items():
        if caller.split(".")[0] not in ("aws_ecs_task_definition", "aws_ecs_service"):
            continue
        direct = {owners.get(name) for name in named(body)}
        hidden = _components_behind_locals(
            [name for name in named(body) if name.startswith("local.")], blocks, owners, named
        )
        found.extend(f"{caller} -> {component}" for component in hidden - direct - {owners.get(caller), "_platform"})
    return sorted(found)


@pytest.mark.p1
@pytest.mark.covers("1.14:AC-1")
def test_no_ecs_resource_reaches_a_component_only_through_a_local(repo_root: Path) -> None:
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra/estate").glob("*.tf")))

    assert _components_only_through_a_local(text) == []


@pytest.mark.p1
@pytest.mark.parametrize(
    "planted",
    [
        'locals {\n  planted = "http://${aws_service_discovery_service.payments_svc.name}"\n}\n',
        "locals {\n  planted = local.planted_host\n  planted_host = aws_service_discovery_service.payments_svc.name\n}\n",
    ],
    ids=["one-local", "chain-of-locals"],
)
@pytest.mark.parametrize(
    "decoy",
    [
        "",
        "  depends_on = [aws_service_discovery_service.payments_svc]\n",
        "  cpu_note = 1 # aws_service_discovery_service.payments_svc\n",
    ],
    ids=["no-decoy", "depends-on", "trailing-comment"],
)
def test_the_local_check_reports_a_planted_violation(repo_root: Path, planted: str, decoy: str) -> None:
    text = "\n".join(p.read_text() for p in sorted((repo_root / "infra/estate").glob("*.tf")))
    wired = _service_url("payments_svc")
    assert wired in text

    header = 'resource "aws_ecs_task_definition" "api" {\n'
    assert header in text
    text = text.replace(header, header + decoy).replace(wired, "local.planted")

    violations = _components_only_through_a_local(text + "\n" + planted)

    assert violations == ["aws_ecs_task_definition.api -> payments-svc"]


@pytest.fixture
def payments_blocks(repo_root: Path) -> dict[str, str]:
    """The parsed Terraform blocks of `infra/estate/payments.tf`."""
    return _blocks((repo_root / "infra/estate/payments.tf").read_text())


@pytest.mark.covers("1.7:AC-3")
def test_card_network_switch_parameter_is_readable_only(payments_blocks: dict[str, str]) -> None:
    policy = payments_blocks["data.aws_iam_policy_document.card_network_switch"]
    assert 'actions   = ["ssm:GetParameter"]' in policy
    assert "resources = [aws_ssm_parameter.card_network_mode.arn]" in policy


@pytest.mark.covers("1.7:AC-3")
def test_payments_svc_finds_card_network_through_service_discovery(payments_blocks: dict[str, str]) -> None:
    assert "aws_service_discovery_service.card_network.name" in payments_blocks["aws_ecs_task_definition.payments_svc"]


@pytest.mark.covers("1.7:AC-3")
def test_card_network_admits_only_payments_svc(payments_blocks: dict[str, str]) -> None:
    sg = payments_blocks["aws_security_group.card_network"]
    assert "security_groups = [aws_security_group.payments_svc.id]" in sg


@pytest.mark.p1
@pytest.mark.covers("1.7:AC-3")
def test_card_network_task_role_can_read_no_other_parameter(repo_root: Path) -> None:
    """Every policy the card-network task role holds: the switch policy, the FIS sidecar's and trace export."""
    sources = "\n".join(path.read_text() for path in sorted((repo_root / "infra/estate").glob("*.tf")))
    blocks = _blocks(sources)
    holders = {
        name: body
        for name, body in blocks.items()
        if re.search(r"aws_iam_role\.card_network_task\b", body) and ".aws_iam_role_policy" in f".{name}"
    }
    assert set(holders) == {
        "aws_iam_role_policy.card_network_switch",
        "aws_iam_role_policy_attachment.card_network_fis_sidecar",
        "aws_iam_role_policy_attachment.trace_export",
    }
    inline = holders["aws_iam_role_policy.card_network_switch"]
    assert "data.aws_iam_policy_document.card_network_switch.json" in inline
    switch = blocks["data.aws_iam_policy_document.card_network_switch"]
    assert switch.count("statement {") == 1
    assert re.findall(r"actions\s*=\s*(\[[^\]]*\])", switch) == ['["ssm:GetParameter"]']
    attached = holders["aws_iam_role_policy_attachment.card_network_fis_sidecar"]
    assert "aws_iam_policy.fis_sidecar.arn" in attached
    sidecar = blocks["aws_iam_policy.fis_sidecar"]
    actions = set(re.findall(r'"([a-z0-9-]+:[A-Za-z*]+)"', sidecar))
    assert actions and not {a for a in actions if "Parameter" in a or a.endswith(":*") or a.startswith("s3:")}
    assert "aws_iam_policy.trace_export.arn" in holders["aws_iam_role_policy_attachment.trace_export"]
    trace = blocks["data.aws_iam_policy_document.trace_export"]
    assert trace.count("statement {") == 1
    assert re.findall(r"actions\s*=\s*(\[[^\]]*\])", trace) == ['["s3:PutObject"]']
