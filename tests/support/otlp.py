"""Small hand-built OTLP JSON trace exports."""

from __future__ import annotations

from datetime import datetime
from typing import Any

SERVER, CLIENT = 2, 3


def export(service: str | None, *spans: dict[str, Any]) -> dict[str, Any]:
    resource = [] if service is None else [{"key": "service.name", "value": {"stringValue": service}}]
    return {"resourceSpans": [{"resource": {"attributes": resource}, "scopeSpans": [{"spans": list(spans)}]}]}


def span(start: datetime, kind: int = CLIENT, span_id: str = "a1", **attributes: str) -> dict[str, Any]:
    """A span starting at `start`; `server__address="x"` sets `server.address`."""
    return {
        "traceId": "t1",
        "spanId": span_id,
        "kind": kind,
        "startTimeUnixNano": str(int(start.timestamp()) * 1_000_000_000),
        "attributes": [{"key": k.replace("__", "."), "value": {"stringValue": v}} for k, v in attributes.items()],
    }
