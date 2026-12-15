"""Field types shared by the published models."""

import re
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BeforeValidator, Field, StringConstraints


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
# Not Literal[1], which also accepts `true`.
VersionOne = Annotated[int, Field(ge=1, le=1)]
# A record's `record_id` or `run_id`.
Ulid = Annotated[str, StringConstraints(pattern=r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$")]
# The id of a Component or a Business Service.
KebabId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
