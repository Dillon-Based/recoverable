"""The Change Cost Forecast of one proposed change (AD-6, AD-11), the tier data the `change-risk-tier` Policy reads,
and the cost model `core.forecast` reads.

`Forecast`'s canonical JSON is the one contract the comment renders from and the Change Forecast Record carries.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, StrictStr, model_validator
from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.types import KebabId, Ulid, VersionOne

Tier = Literal["low", "medium", "high"]
_NonEmpty = Annotated[StrictStr, Field(min_length=1)]
# Seconds, or a multiplier: finite, never negative, and never a YAML `true`.
_Amount = Annotated[float, Strict(), Field(ge=0, allow_inf_nan=False)]
DurationLabel = Literal["measured", "assumed", "unmeasured", "lower bound (aborted)"]
NO_CUSTOMER_IMPACT = "no customer impact in the last Experiment"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Signal(_Frozen):
    """One reason the `change-risk-tier` Policy gave for the tier, such as a replace of a stateful resource."""

    id: _NonEmpty
    message: _NonEmpty


class DurationSource(_Frozen):
    """Where one duration comes from: its label, the anchor Experiment Record (or null) and the cost-model keys used."""

    label: DurationLabel
    record_id: Ulid | None
    keys: tuple[_NonEmpty, ...]  # the `cost-model.yaml` keys used, sorted
    note: _NonEmpty | None = None  # NO_CUSTOMER_IMPACT for a measured 0 s anchor


class Duration(_Frozen):
    """A low-high range of seconds, with its source."""

    low_s: _Amount
    high_s: _Amount
    source: DurationSource

    @model_validator(mode="after")
    def _low_at_most_high(self) -> Self:
        if self.low_s > self.high_s:
            raise ValueError(f"low_s {self.low_s} is above high_s {self.high_s}")
        return self


class SecondsRange(_Frozen):
    """A low-high range of seconds."""

    low_s: _Amount
    high_s: _Amount

    @model_validator(mode="after")
    def _low_at_most_high(self) -> Self:
        if self.low_s > self.high_s:
            raise ValueError(f"low_s {self.low_s} is above high_s {self.high_s}")
        return self


class BeyondTolerance(_Frozen):
    """The seconds by which each Failure Scenario runs past the Impact Tolerance: max(0, duration - tolerance)."""

    contained: SecondsRange
    likely: SecondsRange
    bad: SecondsRange


class ScenarioDurations(_Frozen):
    """The contained, likely and bad Failure Scenario durations of one (Business Service, changed Component) pair.

    `impact_tolerance_s` is the Business Service's Impact Tolerance in the base Catalog, and `beyond_tolerance` how
    far each scenario runs past it; both are null when the base Catalog gives none.
    """

    business_service: KebabId
    component: KebabId
    contained: Duration
    likely: Duration
    bad: Duration
    impact_tolerance_s: _Amount | None = None
    beyond_tolerance: BeyondTolerance | None = None

    @model_validator(mode="after")
    def _breach_exactly_with_a_tolerance(self) -> Self:
        if (self.impact_tolerance_s is None) != (self.beyond_tolerance is None):
            raise ValueError("impact_tolerance_s and beyond_tolerance are both set or both null")
        return self


class Forecast(_Frozen):
    """The Change Risk Tier of the planned change, the signals that set it, and the Policy version that scored it.

    With a cost model, also the Failure Scenario durations of each pair in a changed Component's Blast Radius,
    sorted by pair, and the cost model's version and statement; without one, `durations` is empty and both are null.
    `unpriced` names the harms no figure covers, and is empty when `durations` is.
    """

    change_risk_tier_version: _NonEmpty
    tier: Tier
    signals: tuple[Signal, ...]
    durations: tuple[ScenarioDurations, ...] = ()
    cost_model_version: Annotated[int, Field(ge=1)] | None = None
    cost_model_statement: _NonEmpty | None = None
    unpriced: tuple[_NonEmpty, ...] = ()


class CostRange(BaseModel):
    """One labelled low-high range of `cost-model.yaml`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    low: _Amount
    high: _Amount
    label: _NonEmpty

    @model_validator(mode="after")
    def _low_at_most_high(self) -> Self:
        if self.low > self.high:
            raise ValueError(f"low {self.low} is above high {self.high}")
        return self


class CostDurations(BaseModel):
    """The duration keys of `cost-model.yaml`: seconds, except the fix-forward multiplier."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    alerting_delay_s: CostRange
    manual_rollback_s: CostRange
    fix_forward_multiplier: CostRange
    unmeasured_default_s: CostRange


class CostModel(BaseModel):
    """`cost-model.yaml`: labelled ranges invented for a synthetic estate, as its `statement` says."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Annotated[VersionOne, Strict()]  # so `true` is refused
    statement: _NonEmpty
    durations: CostDurations


class TierThresholds(BaseModel):
    """The point totals at which the Change Risk Tier becomes Medium and High."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    medium: Annotated[int, Strict(), Field(ge=1)]
    high: Annotated[int, Strict(), Field(ge=1)]

    @model_validator(mode="after")
    def _high_at_least_medium(self) -> Self:
        if self.high < self.medium:
            raise ValueError(f"high {self.high} is below medium {self.medium}")
        return self


class TierCombine(BaseModel):
    """The rule that combines the signals into a tier: points per signal id, and the thresholds.

    The Policy owns the signal ids, and gives no tier when one has no points or `thresholds` is absent.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    points: dict[_NonEmpty, Annotated[int, Strict(), Field(ge=0)]] = Field(default_factory=dict)
    thresholds: TierThresholds | None = None


class TierData(BaseModel):
    """`policies/change-risk-tier.yaml`: the stateful resource types and, per type, the attributes that force a replace,
    then the large-change size and the combining rule.

    The last two are optional, so a base from before them still loads.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Annotated[VersionOne, Strict()]  # so `true` is refused
    stateful_types: tuple[_NonEmpty, ...]
    force_replace: dict[_NonEmpty, tuple[_NonEmpty, ...]]
    large_change_resources: Annotated[int, Strict(), Field(ge=1)] | None = None
    combine: TierCombine | None = None

    @model_validator(mode="after")
    def _force_replace_types_are_stateful(self) -> Self:
        unknown = sorted(set(self.force_replace) - set(self.stateful_types))
        if unknown:
            raise ValueError(f"force_replace: {', '.join(unknown)} not in stateful_types")
        return self


def forecast_schema() -> dict[str, object]:
    """The JSON Schema of the Forecast's canonical JSON."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Forecast.model_json_schema()}
