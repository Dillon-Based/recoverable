"""The JSON Schemas published in `schemas/`, generated from the models."""

from __future__ import annotations

from collections.abc import Callable

from recoverable.core import evidence, export, graph, slo
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.model.forecast import forecast_schema

# File name to schema. A new published schema is one more entry here.
_SCHEMAS: dict[str, Callable[[], dict[str, object]]] = {
    "forecast.schema.json": forecast_schema,
    "graph.schema.json": graph.graph_schema,
    "observed.schema.json": graph.observed_schema,
    "record.schema.json": evidence.record_schema,
    "sli-point.schema.json": slo.sli_point_schema,
    "site-data.schema.json": export.site_data_schema,
}


def schema_files() -> dict[str, bytes]:
    """Each schema file's name and its canonical bytes."""
    return {name: canonical_json_bytes(build()) for name, build in _SCHEMAS.items()}
