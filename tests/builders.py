"""Test-data builders with defaults and explicit overrides.

Each builder returns a plain dict, so a test can change or break any field
before a model sees it. The `services.yaml` / `graph.json` shapes (AD-2, AD-4)
have no Pydantic model yet; when one lands in `recoverable.core.model`
(epic-discovery), switch its builder to return it and keep the signature, so tests
keep reading `business_service(impact_tolerance_s=30)` and nothing else changes.

Values are named domain literals, not random data: the core is deterministic
(AD-1), and isolation comes from `tmp_path`, not from unique values.
"""

from __future__ import annotations

from datetime import date
from typing import Any

# Component ids are kebab-case slugs (AD-3). `config-svc` arrives only with the
# example PR (epic-resilience-check).
BASE_COMPONENTS = ("api", "payments-svc", "ledger-svc", "postgres", "redis", "card-network")
BUSINESS_SERVICES = ("make-a-payment", "view-balance")

STARTING_IMPACT_TOLERANCE_S = 180.0  # epic-sample-estate decision, 2026-12-07
PROBE_TIMEOUT_S = 1.0  # B-3 resolution

# The folders under tests/fixtures/ledgers.
FIXTURE_LEDGER_CASES = (
    "records-30-days-old",
    "records-120-days-old",
    "framework-without-records",
    "one-failed-result",
    "two-failed-results",
    "full-coverage-one-failed",
    "one-aborted-result",
)

# What the Control Map in `controls/` stamps on a Discovery Record.
REPO_DISCOVERY_CONTROLS = (
    "nist-csf-2.0:ID.AM",
    "pra-fca:PRA-OR-2.1",
    "pra-fca:PRA-OR-4.1",
    "pra-fca:SYSC-15A.2.1",
    "pra-fca:SYSC-15A.4.1",
)


def probe(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "url": "/healthz",
        "timeout_s": PROBE_TIMEOUT_S,
        "expect_status": [200],
    }
    return record | overrides


def business_service(id: str = "view-balance", **overrides: Any) -> dict[str, Any]:
    expect_status = [200, 202] if id == "make-a-payment" else [200]
    record: dict[str, Any] = {
        "id": id,
        "name": id.replace("-", " ").capitalize(),
        "entry_point": "api",
        "probe": probe(expect_status=expect_status),
        "impact_tolerance_s": STARTING_IMPACT_TOLERANCE_S,
    }
    return record | overrides


def component(id: str, *, third_party: bool = False, entry_point: bool = False) -> dict[str, Any]:
    """A graph Component as `graph.json` writes it."""
    return {"id": id, "third_party": third_party, "entry_point": entry_point}


def dependency(
    business_service: str = "view-balance",
    component: str = "postgres",
    *,
    critical: bool = True,
    noncritical_reason: str | None = None,
) -> dict[str, Any]:
    """A Business Service -> Component Dependency; critical by default (ADR 0001)."""
    return {
        "business_service": business_service,
        "component": component,
        "critical": critical,
        "noncritical_reason": noncritical_reason,
    }


def control_link(control: str, record_kind: str = "discovery", **overrides: Any) -> dict[str, Any]:
    """The fields of one Control Map link."""
    record: dict[str, Any] = {
        "record_kind": record_kind,
        "control": control,
        "rationale": "why",
        "citation": "where",
        "verified_against": {"source": "where", "date": date(2026, 12, 8)},
    }
    return record | overrides


def result(
    business_service: str = "make-a-payment", component: str = "redis", **overrides: Any
) -> dict[str, Any]:
    """One passed Result of an Experiment."""
    record: dict[str, Any] = {
        "business_service": business_service,
        "component": component,
        "disruption_duration_s": 12.5,
        "impact_tolerance_s": STARTING_IMPACT_TOLERANCE_S,
        "aborted": False,
        "passed": True,
    }
    return record | overrides


def probe_timeline(pattern: str, *, step_s: float = 1.0) -> list[dict[str, Any]]:
    """Expand "SFFSSS" into Probe samples, one per `step_s` (S = success, F = failure)."""
    unknown = set(pattern) - {"S", "F"}
    if unknown:
        raise ValueError(f"timeline may contain only S and F, got {sorted(unknown)}")
    return [
        {"offset_s": i * step_s, "ok": ch == "S", "status": 200 if ch == "S" else None}
        for i, ch in enumerate(pattern)
    ]


def tagging_entry(arn: str, tags: tuple[dict[str, str], ...] = ()) -> dict[str, Any]:
    """One `ResourceTagMappingList` entry of the Resource Groups Tagging API."""
    return {"ResourceARN": arn, "Tags": list(tags)}


def peer_row(address: str | None = "db.host", component: str = "postgres") -> dict[str, Any]:
    """One row of the estate's `data_peer_components` output."""
    return {"address": address, "component": component}


def payment_request(payer: str = "acct-a", payee: str = "acct-b", cents: int = 1250) -> dict[str, Any]:
    """A well-formed `POST /payments` body. Build malformed bodies inline, so the defect shows."""
    return {"from_account": payer, "to_account": payee, "amount_cents": cents}
