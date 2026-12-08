"""The JSON Schemas published in `schemas/`, generated from the models."""

from __future__ import annotations

import json
from collections.abc import Callable

from recoverable.core import evidence

# File name to schema. A new published schema is one more entry here.
_SCHEMAS: dict[str, Callable[[], dict[str, object]]] = {
    "record.schema.json": evidence.record_schema,
}


def schema_files() -> dict[str, bytes]:
    """Each schema file's name and its canonical bytes."""
    return {name: canonical_schema_bytes(build()) for name, build in _SCHEMAS.items()}


def canonical_schema_bytes(schema: dict[str, object]) -> bytes:
    """Canonical JSON (AD-5): sorted keys, 2-space indent, trailing newline."""
    return f"{json.dumps(schema, sort_keys=True, indent=2)}\n".encode()
