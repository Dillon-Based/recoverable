"""Behaviour only the deployed estate can show. Operator only, after `make demo` (`make test-live`).

The task-stop and card-network tests change the estate; each puts it back before it ends.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import uuid
from itertools import pairwise
from pathlib import Path

import pytest

from tests.test_sample_payments import _deployed_api_url, call, payment_request

REPO_ROOT = Path(__file__).resolve().parent.parent
REGION = "us-east-1"
CLUSTER = "recoverable-demo"
SWITCH = "/recoverable/card-network/mode"
# The longest gap between successful payments that still counts as "a short blip".
BLIP_S = 10.0

pytestmark = [pytest.mark.live, pytest.mark.p1]


def _client(service: str):
    import boto3

    return boto3.client(service, region_name=REGION)


def _task_arns(service: str) -> list[str]:
    return _client("ecs").list_tasks(cluster=CLUSTER, serviceName=service, desiredStatus="RUNNING")["taskArns"]


def _pay(url: str, sender: str, recipient: str) -> tuple[int, dict]:
    """One new one-cent payment; a request that gets no answer is status 0."""
    try:
        return call(url + "/payments", "POST", payment_request(sender, recipient, 1), str(uuid.uuid4()))
    except (OSError, ValueError):
        return 0, {}


@pytest.mark.covers("1.1:AC-2")
def test_probe_reports_a_success_every_second_for_30_seconds() -> None:
    command = [sys.executable, "-c", "from recoverable.cli.main import main; main()"]
    target = _deployed_api_url() + "/payments"
    process = subprocess.Popen([*command, "probe", "--payment", target], stdout=subprocess.PIPE, text=True)
    time.sleep(31)
    process.send_signal(signal.SIGINT)
    out, _ = process.communicate(timeout=15)

    lines = out.splitlines()
    assert 28 <= len(lines) <= 33, out
    assert [line for line in lines if not line.startswith("SUCCESS ")] == []


@pytest.mark.covers("1.2:AC-2")
def test_every_payments_task_is_a_tagged_ssm_managed_instance() -> None:
    ssm = _client("ssm")
    tasks = set(_task_arns("recoverable-payments-svc"))
    registered = set()
    pages = ssm.get_paginator("describe_instance_information").paginate(
        Filters=[{"Key": "tag-key", "Values": ["ECS_TASK_ARN"]}]
    )
    for page in pages:
        for instance in page["InstanceInformationList"]:
            if instance["PingStatus"] != "Online":
                continue
            tags = ssm.list_tags_for_resource(ResourceType="ManagedInstance", ResourceId=instance["InstanceId"])
            registered |= {tag["Value"] for tag in tags["TagList"] if tag["Key"] == "ECS_TASK_ARN"}

    assert tasks and tasks <= registered, f"not registered: {sorted(tasks - registered)}"


@pytest.mark.timeout(300)
@pytest.mark.covers("1.14:AC-3")
def test_payments_continue_when_one_api_task_is_stopped() -> None:
    url, ecs = _deployed_api_url(), _client("ecs")
    tasks = _task_arns("recoverable-api")
    assert len(tasks) >= 2, "the estate runs two api tasks before one is stopped"

    results: list[tuple[float, int]] = []
    started = time.monotonic()
    stopped = False
    try:
        while (elapsed := time.monotonic() - started) < 90:
            if not stopped and elapsed >= 10:
                ecs.stop_task(cluster=CLUSTER, task=tasks[0], reason="recoverable 1.14 live check")
                stopped = True
            results.append((time.monotonic(), _pay(url, "live-blip-a", "live-blip-b")[0]))
            time.sleep(0.5)
    finally:
        ecs.get_waiter("services_stable").wait(cluster=CLUSTER, services=["recoverable-api"])

    successes = [at for at, status in results if status == 201]
    failures = [status for _, status in results if status != 201]
    assert successes, f"no payment succeeded: {failures[:5]}"
    gaps = [later - earlier for earlier, later in pairwise([started, *successes, results[-1][0]])]
    assert max(gaps) <= BLIP_S, f"{len(failures)} failed, longest gap {max(gaps):.1f}s"
    assert [status for _, status in results[-10:]] == [201] * 10


@pytest.mark.timeout(180)
@pytest.mark.covers("1.7:AC-1")
def test_a_payment_taken_while_the_card_network_fails_settles_once() -> None:
    url, ssm = _deployed_api_url(), _client("ssm")
    recipient = f"live-switch-{uuid.uuid4()}"

    def switch(mode: str) -> None:
        ssm.put_parameter(Name=SWITCH, Value=mode, Type="String", Overwrite=True)

    try:
        switch("fail")
        time.sleep(5)  # several polls of the switch, past its staleness limit
        status, pending = _pay(url, "live-switch-sender", recipient)
        assert (status, pending.get("status")) == (202, "pending_authorization")
        assert call(f"{url}/balance?account={recipient}")[1]["balance_cents"] == 0
    finally:
        switch("ok")

    payment = f"{url}/payments/{pending['payment_id']}"
    deadline = time.monotonic() + 90
    while call(payment)[1]["status"] != "settled" and time.monotonic() < deadline:
        time.sleep(1)
    assert call(payment)[1]["status"] == "settled"
    time.sleep(3)  # a second settlement would show by now
    assert call(f"{url}/balance?account={recipient}")[1]["balance_cents"] == 1


@pytest.mark.timeout(180)
@pytest.mark.covers("1.10:AC-3")
def test_teardown_check_fails_while_the_estate_is_up() -> None:
    done = subprocess.run(["make", "teardown-check"], cwd=REPO_ROOT, capture_output=True, text=True, check=False)

    assert done.returncode != 0
    listed = [line.strip() for line in done.stdout.splitlines() if line.startswith("  ")]
    assert any(line.endswith(":db:recoverable-postgres") for line in listed), done.stdout + done.stderr
    assert any("elasticache" in line and "recoverable-redis" in line for line in listed), done.stdout
    assert any(":loadbalancer/" in line for line in listed), done.stdout
    ecs = _client("ecs")
    for line in listed:
        if ":task-definition/" in line:
            definition = ecs.describe_task_definition(taskDefinition=line.split()[0])["taskDefinition"]
            assert definition["status"] != "INACTIVE", line


@pytest.mark.timeout(600)
@pytest.mark.covers("1.11:AC-1")
def test_make_fixtures_captures_all_four_from_the_deployed_estate(tmp_path: Path) -> None:
    destination = tmp_path / "fixtures"
    done = subprocess.run(
        ["make", "fixtures"],
        cwd=REPO_ROOT,
        env={**os.environ, "RECOVERABLE_FIXTURES_DIR": str(destination)},
        capture_output=True,
        text=True,
        check=False,
    )

    # `publish` scans for secrets and writes nothing if the scan fails.
    assert done.returncode == 0, done.stderr[-2000:]
    written = {path.name for path in destination.rglob("*.json")}
    assert {"plan.json", "untagged-plan.json", "state.json", "trace.json"} <= written
