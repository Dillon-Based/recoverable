"""Test-data builders with defaults and explicit overrides.

The Catalog builders (`probe`, `business_service`, `catalog`) return the models in
`recoverable.core.model.catalog`; their Probes and Impact Tolerance are those of
`tests/fixtures/services-180.yaml`;
a test that needs to break a field writes the YAML-shaped dict itself and parses it.
`graph` and `config_svc_graph` return a `Graph` built from the discovery fixture's `graph.json`.
The other builders return plain dicts in the `graph.json` and ledger shapes (AD-2, AD-4),
so a test can change or break any field before a model sees it.

Values are named domain literals, not random data: the core is deterministic
(AD-1), and isolation comes from `tmp_path`, not from unique values.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from recoverable.core.model.catalog import (
    CompleteBusinessService,
    CompleteCatalog,
    DependencyEntry,
    ImpactTolerance,
    Probe,
)
from recoverable.core.model.graph import Graph

DISCOVERY_GRAPH = Path(__file__).resolve().parent / "fixtures/discovery/graph.json"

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
    "one-forecast",
)

# What the Control Map in `controls/` stamps on a Discovery Record.
REPO_DISCOVERY_CONTROLS = (
    "nist-csf-2.0:ID.AM",
    "pra-fca:PRA-OR-2.1",
    "pra-fca:PRA-OR-4.1",
    "pra-fca:SYSC-15A.2.1",
    "pra-fca:SYSC-15A.4.1",
)


# Each fixture Business Service's own Probe; any other id gets the GET /healthz default.
_PROBES: dict[str, dict[str, Any]] = {
    "make-a-payment": {"method": "POST", "path": "/payments", "expect_status": (201, 202)},
    "view-balance": {"method": "GET", "path": "/balance", "expect_status": (200,)},
}


def probe(**overrides: Any) -> Probe:
    fields: dict[str, Any] = {
        "method": "GET",
        "path": "/healthz",
        "timeout_s": PROBE_TIMEOUT_S,
        "expect_status": (200,),
    }
    return Probe(**(fields | overrides))


def business_service(
    id: str = "view-balance",
    *,
    impact_tolerance_s: float = STARTING_IMPACT_TOLERANCE_S,
    noncritical: dict[str, str] | None = None,
    **overrides: Any,
) -> CompleteBusinessService:
    """A complete Business Service; `noncritical` maps a Component to the reason it is not critical (ADR 0001)."""
    fields: dict[str, Any] = {
        "id": id,
        "name": id.replace("-", " ").capitalize(),
        "entry_point": "api",
        "probe": probe(**_PROBES.get(id, {})),
        "impact_tolerance": ImpactTolerance(seconds=impact_tolerance_s, label="scaled for the demo"),
    }
    if noncritical:
        fields["dependencies"] = {
            component: DependencyEntry(critical=False, noncritical_reason=reason)
            for component, reason in noncritical.items()
        }
    return CompleteBusinessService(**(fields | overrides))


def catalog(*services: CompleteBusinessService, components: tuple[str, ...] = BASE_COMPONENTS) -> CompleteCatalog:
    """A complete Catalog of `services` (by default both fixture Business Services), in id order."""
    services = services or tuple(business_service(id) for id in BUSINESS_SERVICES)
    return CompleteCatalog(components=components, services={s.id: s for s in sorted(services, key=lambda s: s.id)})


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


def graph(components: Iterable[dict[str, Any]] = (), dependencies: Iterable[dict[str, Any]] = ()) -> Graph:
    """The discovery fixture's graph plus `components` and `dependencies` (from `component` and `dependency`)."""
    data = json.loads(DISCOVERY_GRAPH.read_text(encoding="utf-8"))
    data["components"].extend(components)
    data["dependencies"].extend(dependencies)
    return Graph.model_validate_json(json.dumps(data))


def config_svc_graph(*dependents: str) -> Graph:
    """The discovery fixture's graph plus a `config-svc` Component that each of `dependents` critically depends on."""
    return graph([component("config-svc")], [dependency(service, "config-svc") for service in dependents])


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


def result(business_service: str = "make-a-payment", component: str = "redis", **overrides: Any) -> dict[str, Any]:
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
        {"offset_s": i * step_s, "ok": ch == "S", "status": 200 if ch == "S" else None} for i, ch in enumerate(pattern)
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


def forecast_file(repo_root: Path) -> Path:
    """The single priced Change Forecast Record, as committed."""
    (path,) = (repo_root / "tests/fixtures/ledgers/one-forecast").rglob("*.jsonl")
    return path
