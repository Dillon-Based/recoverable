"""The `site-data.json` document: the one export the report page and the dashboard share."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from recoverable.core.model.forecast import (
    BeyondTolerance,
    CostDifference,
    Duration,
    DurationLabel,
    Money,
    ServiceBreach,
    Tier,
)
from recoverable.core.model.graph import Basis
from recoverable.core.model.types import KebabId, UtcDatetime, VersionOne

Status = Literal["Untested", "Passing", "Failing", "Stale"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class GraphStamp(_Frozen):
    basis: Basis
    as_of: UtcDatetime


class Coverage(_Frozen):
    """Passing Critical Dependencies out of all of them; `text` is the display form, such as `8/9`."""

    passing: int
    total: int
    text: str


class Evidence(_Frozen):
    record_id: str
    recorded_at: UtcDatetime


class RecoveryView(_Frozen):
    """The Disruption Duration of one Dependency's latest Result, for the Business Service that lists it.

    `lower_bound` is set when the Experiment aborted; `text` is the display form, to one decimal place.
    """

    seconds: float
    lower_bound: bool
    text: str


class DependencyView(_Frozen):
    component: KebabId
    status: Status
    evidence: Evidence | None
    recovery: RecoveryView | None  # None when the Dependency has no Result yet


class ImpactToleranceView(_Frozen):
    """A Business Service's Impact Tolerance; `text` is the display form, such as `180 s`."""

    seconds: float
    label: str
    text: str


class DisruptionView(_Frozen):
    """The measured Disruption Duration of a Business Service's latest Result.

    `lower_bound` is set when the Experiment aborted, so the true duration is at least `seconds`;
    `text` is the display form, such as `190 s` or `at least 190 s`.
    """

    component: KebabId
    record_id: str
    recorded_at: UtcDatetime
    seconds: float
    lower_bound: bool
    text: str


class BusinessServiceView(_Frozen):
    id: KebabId
    name: str
    coverage: Coverage
    impact_tolerance: ImpactToleranceView
    disruption: DisruptionView | None  # None when the service has no Result yet
    dependencies: tuple[DependencyView, ...]


class ComponentRisk(_Frozen):
    """A Component and the Business Services that critically depend on it."""

    component: KebabId
    business_services: tuple[KebabId, ...]


class ComponentView(_Frozen):
    """A Component of the graph and its Blast Radius: every Business Service that depends on it, critically or not."""

    id: KebabId
    third_party: bool
    entry_point: bool
    blast_radius: tuple[KebabId, ...]


class EdgeView(_Frozen):
    """A Dependency between two Components, caller to callee; `hidden_coupling` marks one only the traces show."""

    source: KebabId = Field(alias="from")
    target: KebabId = Field(alias="to")
    kind: Literal["declared", "observed", "both"]
    hidden_coupling: bool


class ControlView(_Frozen):
    """A Control of the Control Map, its Control Status and the records that evidence it.

    `id` is the Framework-qualified Control id; `latest_recorded_at` is None when no record evidences it.
    """

    framework: str
    id: str
    status: Literal["Evidenced", "Lapsed", "No Evidence"]
    record_ids: tuple[str, ...]
    latest_recorded_at: UtcDatetime | None


class SloView(_Frozen):
    """A Pipeline SLO's attainment and remaining error budget; `attainment` is None with no points, `seeded` marks seeded points in the window."""

    id: KebabId
    name: str
    target: float
    attainment: float | None
    remaining_budget: float
    seeded: bool


class MeasuredView(_Frozen):
    """One later Experiment Record's Result for a pair; `lower_bound` is set when that Result aborted."""

    record_id: str
    started_at: UtcDatetime
    seconds: float
    lower_bound: bool


class ForecastPairView(_Frozen):
    """A pair's predicted durations as recorded, and what later Experiments measured; empty `measured` is unmatched."""

    business_service: KebabId
    component: KebabId
    contained: Duration
    likely: Duration
    bad: Duration
    impact_tolerance_s: float | None
    beyond_tolerance: BeyondTolerance | None
    measured: tuple[MeasuredView, ...]  # by `started_at`, then record id


class ForecastCostView(_Frozen):
    """The recorded Cost at Risk of the whole change, with the seconds beyond Impact Tolerance beside the money."""

    currency: str
    expected: Money
    worst_case: Money
    services: tuple[ServiceBreach, ...]
    services_without_pricing: tuple[KebabId, ...]


class ForecastView(_Frozen):
    """One Change Forecast Record; `cost` is null when the recorded Forecast priced nothing."""

    record_id: str
    pr: int
    merge_commit: str
    as_of: UtcDatetime
    tier: Tier
    cost: ForecastCostView | None
    pairs: tuple[ForecastPairView, ...]


class FallbackSource(_Frozen):
    """A Forecast's DurationSource, except that it may say `hypothetical`: no Experiment measured that duration."""

    label: DurationLabel | Literal["hypothetical"]
    record_id: str | None
    keys: tuple[str, ...]
    note: str | None


class FallbackDuration(_Frozen):
    low_s: float
    high_s: float
    source: FallbackSource


class FallbackPairView(_Frozen):
    business_service: KebabId
    component: KebabId
    contained: FallbackDuration
    likely: FallbackDuration
    bad: FallbackDuration


class FallbackSideView(_Frozen):
    """One side of the comparison: its tier, expected cost, minutes beyond Impact Tolerance and durations."""

    tier: Tier
    expected: Money
    services: tuple[ServiceBreach, ...]
    services_without_pricing: tuple[KebabId, ...]
    pairs: tuple[FallbackPairView, ...]


class FallbackView(_Frozen):
    """What a fallback would save: one change forecast without and with a hypothetical Experiment Record.

    `what_if_record_id` is not in the Evidence Ledger, and `difference` is the expected cost without the fallback
    less the expected cost with it.
    """

    as_of: UtcDatetime
    what_if_record_id: str
    currency: str
    without_fallback: FallbackSideView
    with_fallback: FallbackSideView
    difference: CostDifference


class SiteData(_Frozen):
    schema_version: VersionOne
    as_of: UtcDatetime
    graph: GraphStamp
    coverage: Coverage
    business_services: tuple[BusinessServiceView, ...]
    concentration_risks: tuple[ComponentRisk, ...]  # Components of this system, Third-Party ones excluded
    third_party_components: tuple[ComponentRisk, ...]  # shown apart from the rest
    components: tuple[ComponentView, ...]
    edges: tuple[EdgeView, ...]
    controls: tuple[ControlView, ...]
    slos: tuple[SloView, ...]
    forecasts: tuple[ForecastView, ...]  # by `as_of`, then record id
    fallback: FallbackView | None  # None when there is no comparison file
