"""Evidence Ledger record types (AD-6). Only `core.evidence` imports this module at runtime."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

Ulid = Annotated[str, StringConstraints(pattern=r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$")]


def _parse_rfc_3339(value: object) -> object:
    """Pydantic reads a numeric string such as "20261207" as seconds since 1970."""
    if not isinstance(value, str):
        return value
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", value):
        raise ValueError("must be a UTC RFC 3339 timestamp with Z")
    return datetime.fromisoformat(value)


UtcDatetime = Annotated[
    AwareDatetime,
    BeforeValidator(_parse_rfc_3339),
    AfterValidator(lambda value: value.astimezone(UTC)),
]
Count = Annotated[int, Field(ge=0)]
# Not Literal[1], which also accepts `true`.
VersionOne = Annotated[int, Field(ge=1, le=1)]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class DiscoveryBody(_Frozen):
    basis: Literal["state", "plan"]
    as_of: UtcDatetime
    graph_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    component_count: Count
    unmanaged_resource_count: Count


class DiscoveryRecord(_Frozen):
    schema_version: VersionOne
    record_id: Ulid
    kind: Literal["discovery"]
    recorded_at: UtcDatetime
    run_id: Ulid
    controls: tuple[Annotated[str, StringConstraints(min_length=1)], ...]
    control_map_version: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
    body: DiscoveryBody

    @field_validator("controls")
    @classmethod
    def _sorted_and_unique(cls, controls: tuple[str, ...]) -> tuple[str, ...]:
        if list(controls) != sorted(set(controls)):
            raise ValueError("must be sorted and unique")
        return controls
