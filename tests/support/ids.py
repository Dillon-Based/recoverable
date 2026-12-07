"""Deterministic ULIDs for tests.

The core never generates ids (AD-1); callers pass them in. Tests need ids that
look real (26 Crockford base32 chars, time-ordered) but are identical on every
run, so byte-for-byte comparisons of rendered output stay stable.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid_at(timestamp_ms: int, sequence: int) -> str:
    """Encode a 48-bit millisecond timestamp and an 80-bit sequence as a ULID."""
    if not 0 <= timestamp_ms < 2**48:
        raise ValueError(f"timestamp_ms out of range: {timestamp_ms}")
    if not 0 <= sequence < 2**80:
        raise ValueError(f"sequence out of range: {sequence}")
    value = (timestamp_ms << 80) | sequence
    chars = []
    for _ in range(26):
        chars.append(CROCKFORD[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def ulid_sequence(start: datetime) -> Iterator[str]:
    """Yield ULIDs that share `start`'s timestamp and count up from 1."""
    if start.tzinfo is None:
        raise ValueError("start must be timezone-aware")
    timestamp_ms = int(start.astimezone(UTC).timestamp() * 1000)
    sequence = 0
    while True:
        sequence += 1
        yield ulid_at(timestamp_ms, sequence)
