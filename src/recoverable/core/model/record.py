"""Evidence Ledger record types (AD-6). Only `core.evidence` imports this module at runtime."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
)

from recoverable.core.model.forecast import Forecast
from recoverable.core.model.types import KebabId, Ulid, UtcDatetime, VersionOne

Count = Annotated[int, Field(ge=0)]
NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
HttpStatus = Annotated[int, Field(ge=100, le=599)]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class DiscoveryBody(_Frozen):
    basis: Literal["state", "plan"]
    as_of: UtcDatetime
    graph_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    component_count: Count
    unmanaged_resource_count: Count


class ProbeObservation(_Frozen):
    offset_s: Seconds
    ok: bool
    status: HttpStatus | None  # None on a timeout or connection error; never omitted


class Result(_Frozen):
    business_service: KebabId
    component: KebabId
    disruption_duration_s: Seconds
    impact_tolerance_s: PositiveSeconds
    aborted: bool
    passed: bool

    # On `passed`, not the model, so the error location names the field.
    @field_validator("passed")
    @classmethod
    def _aborted_never_passes(cls, passed: bool, info: ValidationInfo) -> bool:
        if passed and info.data.get("aborted"):
            raise ValueError("must be false when the Result is aborted")
        return passed


ProbeTimeline = Annotated[tuple[ProbeObservation, ...], Field(min_length=1)]


class ExperimentBody(_Frozen):
    target_component: KebabId
    fault_type: NonEmptyStr
    mechanism: NonEmptyStr
    started_at: UtcDatetime
    ended_at: UtcDatetime
    aborted: bool
    results: tuple[Result, ...]
    probe_timelines: dict[KebabId, ProbeTimeline]  # keyed by Business Service id

    @field_validator("probe_timelines")
    @classmethod
    def _every_result_has_a_timeline(
        cls, timelines: dict[str, ProbeTimeline], info: ValidationInfo
    ) -> dict[str, ProbeTimeline]:
        # `results` is absent from `info.data` when it failed its own validation.
        probed = {result.business_service for result in info.data.get("results", ())}
        if missing := sorted(probed - timelines.keys()):
            raise ValueError(f"no timeline for Business Service {', '.join(missing)}")
        return timelines


GitId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class ForecastBody(_Frozen):
    pr: Annotated[int, Field(gt=0, le=2**63 - 1)]  # DuckDB BIGINT
    base_commit: GitId
    merge_commit: GitId
    checked_head: GitId | None
    as_of: UtcDatetime
    labels: tuple[NonEmptyStr, ...]
    input_versions: dict[NonEmptyStr, GitId]
    forecast: Forecast


class _Envelope(_Frozen):
    schema_version: VersionOne
    record_id: Ulid
    recorded_at: UtcDatetime
    run_id: Ulid
    controls: tuple[NonEmptyStr, ...]
    control_map_version: GitId

    @field_validator("controls")
    @classmethod
    def _sorted_and_unique(cls, controls: tuple[str, ...]) -> tuple[str, ...]:
        if list(controls) != sorted(set(controls)):
            raise ValueError("must be sorted and unique")
        return controls


class DiscoveryRecord(_Envelope):
    kind: Literal["discovery"]
    body: DiscoveryBody


class ExperimentRecord(_Envelope):
    kind: Literal["experiment"]
    body: ExperimentBody


class ForecastRecord(_Envelope):
    kind: Literal["forecast"]
    body: ForecastBody


Record = Annotated[DiscoveryRecord | ExperimentRecord | ForecastRecord, Field(discriminator="kind")]
