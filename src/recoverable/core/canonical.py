"""The one JSON byte format for committed files (AD-5)."""

from __future__ import annotations

import json


def canonical_json_bytes(value: object) -> bytes:
    """Canonical JSON (AD-5): sorted keys, 2-space indent, trailing newline."""
    return f"{json.dumps(value, sort_keys=True, indent=2)}\n".encode()
