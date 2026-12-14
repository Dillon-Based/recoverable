"""Select the Experiment Records an operator session produced.

The ledger checks read `evidence/ledger`, which holds every past run. Taking "the
latest matching record" lets an earlier session satisfy a check for an Experiment
that did not run today. When the operator sets `RECOVERABLE_SESSION_RECORDS` to the
record ids this session wrote (comma or space separated), the checks see only
those records. Unset, they fall back to the whole ledger.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from typing import TypeVar

ENV = "RECOVERABLE_SESSION_RECORDS"

R = TypeVar("R")


def session_ids() -> frozenset[str] | None:
    """The ids the operator named, or None when the variable is unset or blank."""
    ids = frozenset(i for i in re.split(r"[\s,]+", os.environ.get(ENV, "")) if i)
    return ids or None


def in_session[R](records: Iterable[R]) -> list[R]:
    """`records` restricted to the session's ids; every named id must be present."""
    records = list(records)
    ids = session_ids()
    if ids is None:
        return records
    found = {r.record_id for r in records}  # type: ignore[attr-defined]
    missing = sorted(ids - found)
    assert not missing, f"{ENV} names records not in the ledger: {', '.join(missing)}"
    return [r for r in records if r.record_id in ids]  # type: ignore[attr-defined]
