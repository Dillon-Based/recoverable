"""Test-data builders with defaults and explicit overrides.

Each builder returns a plain dict shaped like the `services.yaml` / `graph.json`
records in architecture-recoverable.md (AD-2, AD-4). When `recoverable.core.model`
lands (epic-sample-estate / epic-discovery), switch each builder to return the
Pydantic model and keep the signature, so tests keep reading
`business_service(impact_tolerance_s=30)` and nothing else changes.

Values are named domain literals, not random data: the core is deterministic
(AD-1), and isolation comes from `tmp_path`, not from unique values.
"""

from __future__ import annotations

from typing import Any

# Component ids are kebab-case slugs (AD-3). `config-svc` arrives only with the
# example PR (epic-resilience-check).
BASE_COMPONENTS = ("api", "payments-svc", "ledger-svc", "postgres", "redis", "card-network")
BUSINESS_SERVICES = ("make-a-payment", "view-balance")

STARTING_IMPACT_TOLERANCE_S = 180.0  # epic-sample-estate decision, 2026-12-07
PROBE_TIMEOUT_S = 1.0  # B-3 resolution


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


def probe_timeline(pattern: str, *, step_s: float = 1.0) -> list[dict[str, Any]]:
    """Expand "SFFSSS" into Probe samples, one per `step_s` (S = success, F = failure)."""
    unknown = set(pattern) - {"S", "F"}
    if unknown:
        raise ValueError(f"timeline may contain only S and F, got {sorted(unknown)}")
    return [
        {"offset_s": i * step_s, "ok": ch == "S", "status": 200 if ch == "S" else None}
        for i, ch in enumerate(pattern)
    ]
