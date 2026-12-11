"""Story 5.6: the committed ledger and Runbooks hold the calibrated Experiments. Operator only.

Run after the sequence in the README ("Calibrate the Impact Tolerances"). It reads
`evidence/ledger`, `services.yaml` and `runbooks/`, not AWS. That postgres really
failed over is checked by the operator against the RDS events (README step 3).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.core.model.record import ExperimentRecord

ROOT = Path(__file__).resolve().parent.parent
COMPONENTS = ("api", "payments-svc", "ledger-svc", "postgres", "redis", "card-network")


def _latest(target: str) -> ExperimentRecord:
    records = [
        r
        for r in load_records(ROOT / "evidence" / "ledger")
        if isinstance(r, ExperimentRecord) and r.body.target_component == target and not r.body.aborted
    ]
    assert records, f"no non-aborted Experiment record for {target}"
    return max(records, key=lambda r: r.body.started_at)


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.covers("recoverable--e5-s6--verify", "recoverable--e7-s6--verify")
def test_exactly_one_failed_result_make_a_payment_with_redis() -> None:
    failed = [
        (target, result.business_service)
        for target in COMPONENTS
        for result in _latest(target).body.results
        if not result.passed
    ]
    assert failed == [("redis", "make-a-payment")]


@pytest.mark.live
@pytest.mark.p1
def test_every_latest_result_carries_the_committed_tolerance() -> None:
    services = yaml.safe_load((ROOT / "services.yaml").read_text())["services"]
    for target in COMPONENTS:
        for result in _latest(target).body.results:
            assert result.impact_tolerance_s == services[result.business_service]["impact_tolerance"]["seconds"], (
                f"{target} ran under an older tolerance: re-run it after editing services.yaml"
            )


@pytest.mark.live
@pytest.mark.p1
def test_tolerance_sits_between_the_redis_fault_and_half_of_it() -> None:
    fault = yaml.safe_load((ROOT / "experiments.yaml").read_text())["redis"]["fault_duration_s"]
    services = yaml.safe_load((ROOT / "services.yaml").read_text())["services"]
    for service_id, service in services.items():
        tolerance = service["impact_tolerance"]["seconds"]
        assert tolerance < fault < 2 * tolerance, service_id


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.parametrize("service", ["make-a-payment", "view-balance"])
@pytest.mark.covers("recoverable--e5-s6--verify")
def test_runbook_shows_last_tested_data_for_every_critical_dependency(service: str) -> None:
    text = (ROOT / "runbooks" / f"{service}.md").read_text()
    section = text.split("## Critical Dependencies", 1)[1]
    dependencies = re.findall(r"^- `[\w-]+`$", section, re.MULTILINE)
    assert dependencies
    assert "Dependency Status: Untested" not in section
    assert section.count("Latest Result:") == len(dependencies)
