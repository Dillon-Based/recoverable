/* Generated from schemas/site-data.schema.json by `npm run types`. Generated, do not edit. */

export type AsOf = string;
export type Passing = number;
export type Text = string;
export type Total = number;
export type Component = string;
export type RecordId = string;
export type RecordedAt = string;
export type Status = "Untested" | "Passing" | "Failing" | "Stale";
export type Dependencies = DependencyView[];
export type Component1 = string;
export type LowerBound = boolean;
export type RecordId1 = string;
export type RecordedAt1 = string;
export type Seconds = number;
export type Text1 = string;
export type Id = string;
export type Label = string;
export type Seconds1 = number;
export type Text2 = string;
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
  status: Status;
}
export interface Evidence {
  record_id: RecordId;
  recorded_at: RecordedAt;
}
/**
 * The measured Disruption Duration of a Business Service's latest Result.
 *
 * `lower_bound` is set when the Experiment aborted, so the true duration is at least `seconds`;
 * `text` is the display form, such as `190 s` or `at least 190 s`.
 */
export interface DisruptionView {
  component: Component1;
  lower_bound: LowerBound;
  record_id: RecordId1;
  recorded_at: RecordedAt1;
  seconds: Seconds;
  text: Text1;
}
/**
 * A Business Service's Impact Tolerance; `text` is the display form, such as `180 s`.
 */
export interface ImpactToleranceView {
  label: Label;
  seconds: Seconds1;
  text: Text2;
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
export interface GraphStamp {
  as_of: AsOf1;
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
