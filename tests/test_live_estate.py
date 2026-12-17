"""Behaviour only the deployed estate can show. Operator only, after `make demo` (`make test-live`).

The task-stop and card-network tests change the estate; each puts it back before it ends.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest

from tests.support.waiting import ticks, wait_until
from tests.test_sample_payments import _deployed_api_url, call, payment_request

REPO_ROOT = Path(__file__).resolve().parent.parent
REGION = "us-east-1"
CLUSTER = "recoverable-demo"
SWITCH = "/recoverable/card-network/mode"
# The longest gap between successful payments that still counts as "a short blip".
BLIP_S = 10.0
# The failover load: how long it runs, when the task is stopped, and how many payments must succeed at the end.
LOAD_S, STOP_AFTER_S, PAY_EVERY_S, RECOVERED_PAYMENTS = 90, 10, 0.5, 10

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


def _take_pending_payment(url: str, switch: Callable[[str], None]) -> tuple[str, dict]:
    """Fail the card network and pay until one payment is pending: its recipient and body.

    A payment made before `payments-svc` sees the switch settles at once, to a recipient of its own.
    """

    def attempt() -> tuple[str, dict] | None:
        recipient = f"live-switch-{uuid.uuid4()}"
        status, payment = _pay(url, "live-switch-sender", recipient)
        return (recipient, payment) if (status, payment.get("status")) == (202, "pending_authorization") else None

    switch("fail")
    taken = wait_until(attempt, timeout_s=30)
    assert taken, "no payment became pending while the card network was failing"
    return taken


def _wait_for_settlement(url: str, payment: dict) -> str:
    path = f"{url}/payments/{payment['payment_id']}"
    wait_until(lambda: call(path)[1].get("status") == "settled", timeout_s=90)
    return call(path)[1]["status"]


@pytest.mark.timeout(90)
@pytest.mark.covers("1.1:AC-2")
def test_probe_reports_a_success_every_second_for_30_seconds() -> None:
    command = [sys.executable, "-c", "from recoverable.cli.main import main; main()"]
    target = _deployed_api_url() + "/payments"
    process = subprocess.Popen([*command, "probe", "--payment", target], stdout=subprocess.PIPE, text=True)
    try:
        # The 30 seconds start at the first report, so a slow interpreter start does not shorten them.
        first = process.stdout.readline()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=30)  # returns early only if the probe stops by itself
        process.send_signal(signal.SIGINT)
        out = first + process.stdout.read()
        process.wait(timeout=15)
    finally:
        process.kill()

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
        for elapsed in ticks(LOAD_S, PAY_EVERY_S):
            if not stopped and elapsed >= STOP_AFTER_S:
                ecs.stop_task(cluster=CLUSTER, task=tasks[0], reason="recoverable 1.14 live check")
                stopped = True
            results.append((time.monotonic(), _pay(url, "live-blip-a", "live-blip-b")[0]))
    finally:
        ecs.get_waiter("services_stable").wait(cluster=CLUSTER, services=["recoverable-api"])

    successes = [at for at, status in results if status == 201]
    failures = [status for _, status in results if status != 201]
    assert successes, f"no payment succeeded: {failures[:5]}"
    gaps = [later - earlier for earlier, later in pairwise([started, *successes, results[-1][0]])]
    assert max(gaps) <= BLIP_S, f"{len(failures)} failed, longest gap {max(gaps):.1f}s"
    assert [status for _, status in results[-RECOVERED_PAYMENTS:]] == [201] * RECOVERED_PAYMENTS


@pytest.mark.timeout(300)
@pytest.mark.covers("1.7:AC-1")
def test_a_payment_taken_while_the_card_network_fails_settles_once() -> None:
    url, ssm = _deployed_api_url(), _client("ssm")

    def switch(mode: str) -> None:
        ssm.put_parameter(Name=SWITCH, Value=mode, Type="String", Overwrite=True)

    def balance(account: str) -> int:
        return call(f"{url}/balance?account={account}")[1]["balance_cents"]

    try:
        recipient, payment = _take_pending_payment(url, switch)
        assert balance(recipient) == 0
        switch("ok")
        assert _wait_for_settlement(url, payment) == "settled"

        # A second pending payment, taken after the first settled, can only be settled by a later
        # pass of the retry worker. That pass had its chance to settle the first one again.
        _, later = _take_pending_payment(url, switch)
        switch("ok")
        assert _wait_for_settlement(url, later) == "settled"
    finally:
        switch("ok")

    assert balance(recipient) == 1


@pytest.mark.timeout(180)
@pytest.mark.covers("1.10:AC-3")
def test_teardown_check_fails_while_the_estate_is_up() -> None:
    done = subprocess.run(["make", "teardown-check"], cwd=REPO_ROOT, capture_output=True, text=True, check=False)

    assert done.returncode != 0
    listed = [line.strip() for line in done.stdout.splitlines() if line.startswith("  ")]
    assert any(line.endswith(":db:recoverable-postgres") for line in listed), done.stdout + done.stderr
    assert any("elasticache" in line and "recoverable-redis" in line for line in listed), done.stdout
    assert any(":loadbalancer/" in line for line in listed), done.stdout
    definitions = [line.split()[0] for line in listed if ":task-definition/" in line]
    assert definitions, done.stdout
    ecs = _client("ecs")
    for arn in definitions:
        assert ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]["status"] != "INACTIVE", arn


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
