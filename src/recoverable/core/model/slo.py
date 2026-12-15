"""Pipeline SLO definitions, SLI points and the evaluated status."""

import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, StrictBool, StrictInt, model_validator

from recoverable.core.model.types import KebabId, UtcDatetime, VersionOne


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SloDefinition(_Frozen):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    id: KebabId
    name: Annotated[str, Field(min_length=1)]
    sli: KebabId
    target: Annotated[float, Field(gt=0, le=1)]
    window_days: Annotated[int, Field(ge=1)]
    threshold_seconds: Annotated[float, Field(gt=0)] | None = None


class SloFile(_Frozen):
    schema_version: Annotated[VersionOne, Strict()]  # so `true` is refused
    slos: tuple[SloDefinition, ...]

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        ids = [slo.id for slo in self.slos]
        for slo_id in ids:
            if ids.count(slo_id) > 1:
                raise ValueError(f"slos: id {slo_id!r} is declared twice")
        return self


class SliPoint(_Frozen):
    """One day's measurement of one SLI, from one run (None: not from a run)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: VersionOne
    sli: KebabId
    day: datetime.date
    run_id: StrictInt | None
    value: float
    good: StrictBool
    as_of: UtcDatetime
    seeded: StrictBool


class WorkflowRun(_Frozen):
    """One completed run of a workflow, as the Actions API reports it."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    id: StrictInt
    conclusion: str | None
    run_started_at: UtcDatetime
    updated_at: UtcDatetime
    head_sha: str | None = None


class SloStatus(_Frozen):
    id: KebabId
    sli: KebabId
    target: float
    window_days: int
    events: int
    bad_seen: int
    bad_allowed: float
    attainment: float | None
    remaining_budget: float
    seeded: bool
