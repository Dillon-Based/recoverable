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
export type BusinessServices1 = string[];
export type Component2 = string;
export type ConcentrationRisks = ComponentRisk[];
export type AsOf1 = string;
export type Basis = "state" | "plan";
export type SchemaVersion = number;
export type ThirdPartyComponents = ComponentRisk[];

export interface SiteData {
  as_of: AsOf;
  business_services: BusinessServices;
  concentration_risks: ConcentrationRisks;
  coverage: Coverage;
  graph: GraphStamp;
  schema_version: SchemaVersion;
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
 * A Component and the Business Services that critically depend on it.
 */
export interface ComponentRisk {
  business_services: BusinessServices1;
  component: Component2;
}
export interface GraphStamp {
  as_of: AsOf1;
  basis: Basis;
}
