"""The Change Cost Forecast of one proposed change (AD-6, AD-11), the tier data the `change-risk-tier` Policy reads,
and the cost model `core.forecast` reads.

`Forecast`'s canonical JSON is the one contract the comment renders from and the Change Forecast Record carries.
"""

from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, Strict, StrictStr, model_validator
from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.types import KebabId, Ulid, UtcDatetime, VersionOne

Tier = Literal["low", "medium", "high"]
_NonEmpty = Annotated[StrictStr, Field(min_length=1)]
# Seconds, or a multiplier: finite, never negative, and never a YAML `true`.
_Amount = Annotated[float, Strict(), Field(ge=0, allow_inf_nan=False)]
DurationLabel = Literal["measured", "assumed", "unmeasured", "lower bound (aborted)"]
MoneyLabel = Literal["assumed", "unmeasured"]
_Fraction = Annotated[float, Strict(), Field(ge=0, le=1, allow_inf_nan=False)]
NO_CUSTOMER_IMPACT = "no customer impact in the last Experiment"
# The Failure Scenarios in order: the field names `ScenarioDurations`, `BeyondTolerance`, `ServiceBreach`,
# `AppliedWeights` and `CostAtRisk` share.
SCENARIOS = ("contained", "likely", "bad")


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


class Money(_Frozen):
    """A low-high money range in the pricing currency, with its label and what it came from."""

    low: _Amount
    high: _Amount
    label: MoneyLabel  # `unmeasured` when any duration behind it is unmeasured
    keys: tuple[_NonEmpty, ...]  # the `cost-model.yaml` keys under `pricing`, sorted
    record_ids: tuple[Ulid, ...]  # the Experiment Records behind its durations, sorted

    @model_validator(mode="after")
    def _low_at_most_high(self) -> Self:
        if self.low > self.high:
            raise ValueError(f"low {self.low} is above high {self.high}")
        return self


class ProbabilityBand(_Frozen):
    """P(failure) for the Change Risk Tier: a placeholder until calibrated."""

    low: _Fraction
    high: _Fraction
    label: _NonEmpty


class AppliedWeights(_Frozen):
    """P(scenario) as used in the expected cost, after any move of the likely weight to bad."""

    contained: _Fraction
    likely: _Fraction
    bad: _Fraction
    label: _NonEmpty


class ServiceBreach(_Frozen):
    """The seconds by which the longest duration of one Business Service's pairs runs past its Impact Tolerance.

    All four fields are null when the base Catalog gives the Business Service no Impact Tolerance.
    """

    business_service: KebabId
    impact_tolerance_s: _Amount | None
    contained: SecondsRange | None
    likely: SecondsRange | None
    bad: SecondsRange | None

    @model_validator(mode="after")
    def _breaches_exactly_with_a_tolerance(self) -> Self:
        missing = {value is None for value in (self.impact_tolerance_s, self.contained, self.likely, self.bad)}
        if len(missing) != 1:
            raise ValueError("impact_tolerance_s and the breaches are all set or all null")
        return self


class CostAtRisk(_Frozen):
    """The Cost at Risk of the change: each Failure Scenario's cost, the expected cost and the worst case.

    `worst_case` is the bad scenario, not weighted. `services` holds the minutes beyond Impact Tolerance that stand
    beside the money, and `services_without_pricing` names those with no `pricing.business_services` entry.
    """

    currency: _NonEmpty
    failure_probability: ProbabilityBand
    weights: AppliedWeights
    irreversible: bool  # the likely weight moved to bad
    contained: Money
    likely: Money
    bad: Money
    expected: Money
    worst_case: Money
    services: tuple[ServiceBreach, ...]
    services_without_pricing: tuple[KebabId, ...]


class Forecast(_Frozen):
    """The Change Risk Tier of the planned change, the signals that set it, and the Policy version that scored it.

    With a cost model, also the Failure Scenario durations of each pair in a changed Component's Blast Radius,
    sorted by pair, and the cost model's version and statement; without one, `durations` is empty and both are null.
    `unpriced` names the harms no figure covers, and is empty when `durations` is. `cost` is null unless the cost
    model has `pricing` and `durations` is not empty.
    """

    change_risk_tier_version: _NonEmpty
    tier: Tier
    signals: tuple[Signal, ...]
    durations: tuple[ScenarioDurations, ...] = ()
    cost_model_version: Annotated[int, Field(ge=1)] | None = None
    cost_model_statement: _NonEmpty | None = None
    unpriced: tuple[_NonEmpty, ...] = ()
    cost: CostAtRisk | None = None


class CostDifference(_Frozen):
    """A low-high money range that may be negative: one expected cost less another, at like ends of their inputs."""

    low: Annotated[float, Field(allow_inf_nan=False)]
    high: Annotated[float, Field(allow_inf_nan=False)]
    label: MoneyLabel

    @model_validator(mode="after")
    def _low_at_most_high(self) -> Self:
        if self.low > self.high:
            raise ValueError(f"low {self.low} is above high {self.high}")
        return self


class FallbackComparison(_Frozen):
    """One change forecast twice: from the Evidence Ledger alone, and with a hypothetical Experiment Record over it.

    `what_if_record_id` names that record, which is not in the Evidence Ledger. `difference` is the expected cost
    without the fallback less the expected cost with it.
    """

    schema_version: VersionOne
    as_of: UtcDatetime
    what_if_record_id: Ulid
    without_fallback: Forecast
    with_fallback: Forecast
    difference: CostDifference

    @model_validator(mode="after")
    def _both_priced(self) -> Self:
        if self.without_fallback.cost is None or self.with_fallback.cost is None:
            raise ValueError("both forecasts must have a Cost at Risk")
        return self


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


class RateRange(CostRange):
    """A CostRange of a rate or a probability: never above 1."""

    @model_validator(mode="after")
    def _at_most_one(self) -> Self:
        if self.high > 1:
            raise ValueError(f"high {self.high} is above 1")
        return self


class _Input(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ByTier[T](_Input):
    """One value for each Change Risk Tier."""

    low: T
    medium: T
    high: T


class ByScenario(_Input):
    """One labelled range for each Failure Scenario."""

    contained: CostRange
    likely: CostRange
    bad: CostRange


class ScenarioWeights(_Input):
    """The fixed P(contained), P(likely) and P(bad) of one tier; they sum to 1."""

    contained: _Fraction
    likely: _Fraction
    bad: _Fraction
    label: _NonEmpty

    @model_validator(mode="after")
    def _sum_to_one(self) -> Self:
        total = self.contained + self.likely + self.bad
        if abs(total - 1) > 1e-9:
            raise ValueError(f"contained + likely + bad is {total:g}, not 1")
        return self


class CreditStep(CostRange):
    """The SLA credit owed once the minutes beyond Impact Tolerance are above `beyond_min`."""

    beyond_min: _Amount


class ServicePricing(_Input):
    """The inputs of one Business Service: lost payments, support load and SLA credits."""

    payments_per_minute: CostRange  # off-peak (low) to peak (high)
    fee_per_payment: CostRange
    recapture_rate: RateRange
    affected_customers: CostRange
    sla_credits: tuple[CreditStep, ...]  # empty when no credit is owed

    @model_validator(mode="after")
    def _credit_steps_rise(self) -> Self:
        for before, after in zip(self.sla_credits, self.sla_credits[1:], strict=False):
            if after.beyond_min <= before.beyond_min or after.low < before.low or after.high < before.high:
                raise ValueError(f"sla_credits: the step at beyond_min {after.beyond_min:g} does not rise")
        return self


class ComponentPricing(_Input):
    """What one Component changes: its own recapture of lost payments, and the data repair a failure leaves."""

    recapture_rate: RateRange | None = None
    data_repair_hours: ByScenario | None = None


class SupportPricing(_Input):
    contacts_per_customer_minute: CostRange
    cost_per_contact: CostRange


class ProductivityPricing(_Input):
    headcount: CostRange
    hourly_rate: CostRange
    degradation_factor: RateRange


class IncidentLaborPricing(_Input):
    responders: ByScenario
    loaded_hourly_rate: CostRange
    follow_up_multiplier: CostRange


class Pricing(_Input):
    """The money inputs of `cost-model.yaml`; all of them, or no `pricing` block at all."""

    currency: _NonEmpty
    failure_probability: ByTier[RateRange]
    scenario_weights: ByTier[ScenarioWeights]
    business_services: dict[KebabId, ServicePricing]
    components: dict[KebabId, ComponentPricing]
    support: SupportPricing
    productivity: ProductivityPricing
    incident_labor: IncidentLaborPricing
    infra: ByScenario


class CostModel(BaseModel):
    """`cost-model.yaml`: labelled ranges invented for a synthetic estate, as its `statement` says."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Annotated[VersionOne, Strict()]  # so `true` is refused
    statement: _NonEmpty
    durations: CostDurations
    pricing: Pricing | None = None  # absent in a base from before it: durations and no money

    @model_validator(mode="before")
    @classmethod
    def _pricing_is_not_empty(cls, data: object) -> object:
        if isinstance(data, dict) and "pricing" in data and data["pricing"] is None:
            raise ValueError("pricing: present but empty")
        return data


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


TierControl = Literal["rollback-tested", "canary", "deploy-window"]


def _distinct(labels: tuple[str, ...]) -> tuple[str, ...]:
    repeated = sorted({label for label in labels if labels.count(label) > 1})
    if repeated:
        raise ValueError(f"repeated control: {', '.join(repeated)}")
    return labels


_Controls = Annotated[tuple[TierControl, ...], AfterValidator(_distinct)]


class TierControls(BaseModel):
    """Per Change Risk Tier, the PR labels that show the controls it expects; a tier left out expects none.

    The tier-control Policies compare them with the PR's labels; labels never move the tier.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    low: _Controls = ()
    medium: _Controls = ()
    high: _Controls = ()


class TierData(BaseModel):
    """`policies/change-risk-tier.yaml`: the stateful resource types and, per type, the attributes that force a replace,
    then the large-change size, the combining rule and the controls each tier expects.

    The last three are optional, so a base from before them still loads.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Annotated[VersionOne, Strict()]  # so `true` is refused
    stateful_types: tuple[_NonEmpty, ...]
    force_replace: dict[_NonEmpty, tuple[_NonEmpty, ...]]
    large_change_resources: Annotated[int, Strict(), Field(ge=1)] | None = None
    combine: TierCombine | None = None
    controls: TierControls | None = None

    @model_validator(mode="after")
    def _force_replace_types_are_stateful(self) -> Self:
        unknown = sorted(set(self.force_replace) - set(self.stateful_types))
        if unknown:
            raise ValueError(f"force_replace: {', '.join(unknown)} not in stateful_types")
        return self


def forecast_schema() -> dict[str, object]:
    """The JSON Schema of the Forecast's canonical JSON."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Forecast.model_json_schema()}
