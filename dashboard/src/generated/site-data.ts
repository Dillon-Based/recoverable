/* Generated from schemas/site-data.schema.json by `npm run types`. Generated, do not edit. */

export type AsOf = string;
export type Passing = number;
export type Text = string;
export type Total = number;
export type Component = string;
export type RecordId = string;
export type RecordedAt = string;
export type LowerBound = boolean;
export type Seconds = number;
export type Text1 = string;
export type Status = "Untested" | "Passing" | "Failing" | "Stale";
export type Dependencies = DependencyView[];
export type Component1 = string;
export type LowerBound1 = boolean;
export type RecordId1 = string;
export type RecordedAt1 = string;
export type Seconds1 = number;
export type Text2 = string;
export type Id = string;
export type Label = string;
export type Seconds2 = number;
export type Text3 = string;
export type Name = string;
export type BusinessServices = BusinessServiceView[];
export type BlastRadius = string[];
export type EntryPoint = boolean;
export type Id1 = string;
export type ThirdParty = boolean;
export type Components = ComponentView[];
export type BusinessServices1 = string[];
export type Component2 = string;
export type ConcentrationRisks = ComponentRisk[];
export type Framework = string;
export type Id2 = string;
export type LatestRecordedAt = string | null;
export type RecordIds = string[];
export type Status1 = "Evidenced" | "Lapsed" | "No Evidence";
export type Controls = ControlView[];
export type From = string;
export type HiddenCoupling = boolean;
export type Kind = "declared" | "observed" | "both";
export type To = string;
export type Edges = EdgeView[];
export type AsOf1 = string;
export type Currency = string;
export type High = number;
export type Label1 = "assumed" | "unmeasured";
export type Low = number;
export type WhatIfRecordId = string;
export type High1 = number;
export type Keys = string[];
export type Label2 = "assumed" | "unmeasured";
export type Low1 = number;
export type RecordIds1 = string[];
export type HighS = number;
export type LowS = number;
export type Keys1 = string[];
export type Label3 = ("measured" | "assumed" | "unmeasured" | "lower bound (aborted)") | "hypothetical";
export type Note = string | null;
export type RecordId2 = string | null;
export type BusinessService = string;
export type Component3 = string;
export type Pairs = FallbackPairView[];
export type HighS1 = number;
export type LowS1 = number;
export type BusinessService1 = string;
export type ImpactToleranceS = number | null;
export type Services = ServiceBreach[];
export type ServicesWithoutPricing = string[];
export type Tier = "low" | "medium" | "high";
export type AsOf2 = string;
export type Currency1 = string;
export type Services1 = ServiceBreach[];
export type ServicesWithoutPricing1 = string[];
export type MergeCommit = string;
export type HighS2 = number;
export type LowS2 = number;
export type Keys2 = string[];
export type Label4 = "measured" | "assumed" | "unmeasured" | "lower bound (aborted)";
export type Note1 = string | null;
export type RecordId3 = string | null;
export type BusinessService2 = string;
export type Component4 = string;
export type ImpactToleranceS1 = number | null;
export type LowerBound2 = boolean;
export type RecordId4 = string;
export type Seconds3 = number;
export type StartedAt = string;
export type Measured = MeasuredView[];
export type Pairs1 = ForecastPairView[];
export type Pr = number;
export type RecordId5 = string;
export type Tier1 = "low" | "medium" | "high";
export type Forecasts = ForecastView[];
export type AsOf3 = string;
export type Basis = "state" | "plan";
export type SchemaVersion = number;
export type Attainment = number | null;
export type Id3 = string;
export type Name1 = string;
export type RemainingBudget = number;
export type Seeded = boolean;
export type Target = number;
export type Slos = SloView[];
export type ThirdPartyComponents = ComponentRisk[];

export interface SiteData {
  as_of: AsOf;
  business_services: BusinessServices;
  components: Components;
  concentration_risks: ConcentrationRisks;
  controls: Controls;
  coverage: Coverage;
  edges: Edges;
  fallback: FallbackView | null;
  forecasts: Forecasts;
  graph: GraphStamp;
  schema_version: SchemaVersion;
  slos: Slos;
  third_party_components: ThirdPartyComponents;
}
export interface BusinessServiceView {
  coverage: Coverage;
  dependencies: Dependencies;
  disruption: DisruptionView | null;
  id: Id;
  impact_tolerance: ImpactToleranceView;
  name: Name;
}
/**
 * Passing Critical Dependencies out of all of them; `text` is the display form, such as `8/9`.
 */
export interface Coverage {
  passing: Passing;
  text: Text;
  total: Total;
}
export interface DependencyView {
  component: Component;
  evidence: Evidence | null;
  recovery: RecoveryView | null;
  status: Status;
}
export interface Evidence {
  record_id: RecordId;
  recorded_at: RecordedAt;
}
/**
 * The Disruption Duration of one Dependency's latest Result, for the Business Service that lists it.
 *
 * `lower_bound` is set when the Experiment aborted; `text` is the display form, to one decimal place.
 */
export interface RecoveryView {
  lower_bound: LowerBound;
  seconds: Seconds;
  text: Text1;
}
/**
 * The measured Disruption Duration of a Business Service's latest Result.
 *
 * `lower_bound` is set when the Experiment aborted, so the true duration is at least `seconds`;
 * `text` is the display form, such as `190 s` or `at least 190 s`.
 */
export interface DisruptionView {
  component: Component1;
  lower_bound: LowerBound1;
  record_id: RecordId1;
  recorded_at: RecordedAt1;
  seconds: Seconds1;
  text: Text2;
}
/**
 * A Business Service's Impact Tolerance; `text` is the display form, such as `180 s`.
 */
export interface ImpactToleranceView {
  label: Label;
  seconds: Seconds2;
  text: Text3;
}
/**
 * A Component of the graph and its Blast Radius: every Business Service that depends on it, critically or not.
 */
export interface ComponentView {
  blast_radius: BlastRadius;
  entry_point: EntryPoint;
  id: Id1;
  third_party: ThirdParty;
}
/**
 * A Component and the Business Services that critically depend on it.
 */
export interface ComponentRisk {
  business_services: BusinessServices1;
  component: Component2;
}
/**
 * A Control of the Control Map, its Control Status and the records that evidence it.
 *
 * `id` is the Framework-qualified Control id; `latest_recorded_at` is None when no record evidences it.
 */
export interface ControlView {
  framework: Framework;
  id: Id2;
  latest_recorded_at: LatestRecordedAt;
  record_ids: RecordIds;
  status: Status1;
}
/**
 * A Dependency between two Components, caller to callee; `hidden_coupling` marks one only the traces show.
 */
export interface EdgeView {
  from: From;
  hidden_coupling: HiddenCoupling;
  kind: Kind;
  to: To;
}
/**
 * What a fallback would save: one change forecast without and with a hypothetical Experiment Record.
 *
 * `what_if_record_id` is not in the Evidence Ledger, and `difference` is the expected cost without the fallback
 * less the expected cost with it.
 */
export interface FallbackView {
  as_of: AsOf1;
  currency: Currency;
  difference: CostDifference;
  what_if_record_id: WhatIfRecordId;
  with_fallback: FallbackSideView;
  without_fallback: FallbackSideView;
}
/**
 * A low-high money range that may be negative: one expected cost less another, at like ends of their inputs.
 */
export interface CostDifference {
  high: High;
  label: Label1;
  low: Low;
}
/**
 * One side of the comparison: its tier, expected cost, minutes beyond Impact Tolerance and durations.
 */
export interface FallbackSideView {
  expected: Money;
  pairs: Pairs;
  services: Services;
  services_without_pricing: ServicesWithoutPricing;
  tier: Tier;
}
/**
 * A low-high money range in the pricing currency, with its label and what it came from.
 */
export interface Money {
  high: High1;
  keys: Keys;
  label: Label2;
  low: Low1;
  record_ids: RecordIds1;
}
export interface FallbackPairView {
  bad: FallbackDuration;
  business_service: BusinessService;
  component: Component3;
  contained: FallbackDuration;
  likely: FallbackDuration;
}
export interface FallbackDuration {
  high_s: HighS;
  low_s: LowS;
  source: FallbackSource;
}
/**
 * A Forecast's DurationSource, except that it may say `hypothetical`: no Experiment measured that duration.
 */
export interface FallbackSource {
  keys: Keys1;
  label: Label3;
  note: Note;
  record_id: RecordId2;
}
/**
 * The seconds by which the longest duration of one Business Service's pairs runs past its Impact Tolerance.
 *
 * All four fields are null when the base Catalog gives the Business Service no Impact Tolerance.
 */
export interface ServiceBreach {
  bad: SecondsRange | null;
  business_service: BusinessService1;
  contained: SecondsRange | null;
  impact_tolerance_s: ImpactToleranceS;
  likely: SecondsRange | null;
}
/**
 * A low-high range of seconds.
 */
export interface SecondsRange {
  high_s: HighS1;
  low_s: LowS1;
}
/**
 * One Change Forecast Record; `cost` is null when the recorded Forecast priced nothing.
 */
export interface ForecastView {
  as_of: AsOf2;
  cost: ForecastCostView | null;
  merge_commit: MergeCommit;
  pairs: Pairs1;
  pr: Pr;
  record_id: RecordId5;
  tier: Tier1;
}
/**
 * The recorded Cost at Risk of the whole change, with the seconds beyond Impact Tolerance beside the money.
 */
export interface ForecastCostView {
  currency: Currency1;
  expected: Money;
  services: Services1;
  services_without_pricing: ServicesWithoutPricing1;
  worst_case: Money;
}
/**
 * A pair's predicted durations as recorded, and what later Experiments measured; empty `measured` is unmatched.
 */
export interface ForecastPairView {
  bad: Duration;
  beyond_tolerance: BeyondTolerance | null;
  business_service: BusinessService2;
  component: Component4;
  contained: Duration;
  impact_tolerance_s: ImpactToleranceS1;
  likely: Duration;
  measured: Measured;
}
/**
 * A low-high range of seconds, with its source.
 */
export interface Duration {
  high_s: HighS2;
  low_s: LowS2;
  source: DurationSource;
}
/**
 * Where one duration comes from: its label, the anchor Experiment Record (or null) and the cost-model keys used.
 */
export interface DurationSource {
  keys: Keys2;
  label: Label4;
  note?: Note1;
  record_id: RecordId3;
}
/**
 * The seconds by which each Failure Scenario runs past the Impact Tolerance: max(0, duration - tolerance).
 */
export interface BeyondTolerance {
  bad: SecondsRange;
  contained: SecondsRange;
  likely: SecondsRange;
}
/**
 * One later Experiment Record's Result for a pair; `lower_bound` is set when that Result aborted.
 */
export interface MeasuredView {
  lower_bound: LowerBound2;
  record_id: RecordId4;
  seconds: Seconds3;
  started_at: StartedAt;
}
export interface GraphStamp {
  as_of: AsOf3;
  basis: Basis;
}
/**
 * A Pipeline SLO's attainment and remaining error budget; `attainment` is None with no points, `seeded` marks seeded points in the window.
 */
export interface SloView {
  attainment: Attainment;
  id: Id3;
  name: Name1;
  remaining_budget: RemainingBudget;
  seeded: Seeded;
  target: Target;
}
