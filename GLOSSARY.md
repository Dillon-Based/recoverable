# Recoverable

Recoverable derives recovery Runbooks for important Business Services from real infrastructure state, proves them with Experiments, and records the outcomes as control-mapped evidence.

## Services and the graph

**Discovery**:
Deriving Components, Dependencies and Unmanaged Resources from Terraform and the live environment.
_Avoid_: Scan, crawl, inventory

**Business Service**:
An important business service declared in the Catalog (e.g. "Make a payment"), judged against its own Impact Tolerance.
_Avoid_: Service (unqualified), important business service (in code), app

**Catalog**:
The declared Business Services and Components (`services.yaml`): each Business Service's entry point, Probe, Impact Tolerance, non-critical Dependencies with their reasons, and `does_not_call` opt-outs. A Catalog is complete when every Business Service has a Probe and an Impact Tolerance; only the Resilience Check accepts an incomplete one, and reports it as a policy finding.
_Avoid_: Service catalog file, registry, services.yaml (in prose)

**Component**:
Any deployed thing a Business Service can depend on: an ECS service, a database, a cache, a stubbed third party.
_Avoid_: Service (unqualified), resource (when the deployed thing is meant), node

**Dependency**:
A directed relationship from a Business Service to a Component it needs, reachable from the Business Service's entry point without entering a Component the catalog says it does not call (`does_not_call`, with a reason). That opt-out is not a dependency list: anything else reachable, including a new Component, is a Dependency.
_Avoid_: Edge (outside graph code), link

**Declared Dependency**:
A Dependency read from references in Terraform, so it is known before the Component is deployed.
_Avoid_: Static edge

**Observed Dependency**:
A Dependency seen in OpenTelemetry traces of real or Probe traffic. One with no matching Declared Dependency is a hidden coupling.
_Avoid_: Runtime edge

**Third-Party Component**:
A Component outside the firm's control, such as the card network.
_Avoid_: Vendor, external service

**Concentration Risk**:
A Component that two or more Business Services critically depend on.
_Avoid_: Single point of failure

**Blast Radius**:
The set of Business Services that depend on a Component, critically or not; it decides which Business Services an Experiment probes. A Blast Radius of two or more over Critical Dependencies is a Concentration Risk.
_Avoid_: Impact scope

**Critical Dependency**:
A Dependency in scope for testing. Every Dependency is critical unless the catalog marks it non-critical with a stated reason.
_Avoid_: Important dependency

## Recovery and testing

**Impact Tolerance**:
The maximum Disruption Duration a Business Service can tolerate; the sole pass/fail threshold for Experiments.
_Avoid_: RTO, SLA, recovery target

**Runbook**:
The recovery document for one Business Service, generated from the graph and evidence.
_Avoid_: Plan, recovery plan (except in marketing copy), playbook

**Probe**:
A synthetic transaction against a Business Service's entry point, run repeatedly to tell whether the Business Service is working. Its traffic is tagged as synthetic.
_Avoid_: Health check, ping

**Experiment**:
One fault injected against one target Component, during which every Business Service depending on that Component is probed.
_Avoid_: Chaos test, drill, test

**Result**:
The outcome of an Experiment for one Business Service and Dependency: its Disruption Duration and whether it passed.
_Avoid_: Outcome, score

**Failed Result**:
A Result whose Disruption Duration exceeded its Business Service's Impact Tolerance; it makes the Dependency Status Failing.
_Avoid_: Failing Result

**Disruption Duration**:
Time from a failed probe to the first of three consecutive successful probes, for the longest such outage in the run; zero if the probe never fails.
_Avoid_: Recovery time, downtime, RTO

**Abort ceiling**:
The seconds after which an unrecovered Experiment is aborted: twice the strictest Impact Tolerance among its Business Services, at most 600. An aborted Result's Disruption Duration is a lower bound, since the outage was still going on at the ceiling.
_Avoid_: Abort deadline (in prose), timeout

**Dependency Status**:
A Critical Dependency's testing state: Untested, Passing, Failing, or Stale (latest Result older than 90 days).
_Avoid_: Tested / not tested

**Coverage**:
The share of Critical Dependencies whose Dependency Status is Passing.
_Avoid_: Test coverage (code-coverage sense)

## Evidence

**Evidence Ledger**:
The append-only record of every Discovery Record and Experiment Record, each mapped to control IDs.
_Avoid_: Audit log, evidence store

**Discovery Record**:
Evidence that the Component inventory and Dependencies were derived at a point in time.
_Avoid_: Inventory snapshot

**Experiment Record**:
Evidence of one Experiment and all of its Results.
_Avoid_: Test report, run log

**Control**:
One requirement within a Framework that evidence can satisfy, such as NIST CSF `RC.RP` or a DORA article.
_Avoid_: Requirement, rule

**Control Map**:
The data linking each record type to the Controls it evidences, with a one-line rationale per link.
_Avoid_: Compliance mapping, crosswalk

**Framework**:
A published source of Controls, such as NIST CSF 2.0, DORA, or UK PRA/FCA operational resilience rules.
_Avoid_: Standard, regime

**Control Status**:
Whether a Control has current evidence: Evidenced (latest mapped record within 90 days), Lapsed (older), or No Evidence.
_Avoid_: Stale (reserved for Dependency Status)

## Change and drift

**Unmanaged Resource**:
Something running in the live environment that has no counterpart in Terraform state.
_Avoid_: Drift, shadow resource

**Drift**:
A difference between Terraform-declared state and live state for a managed resource, in Terraform's own sense.
_Avoid_: Using it for Unmanaged Resources, Runbook Diffs, or Untested Dependencies

**Runbook Diff**:
The change to a Runbook caused by a proposed infrastructure change.
_Avoid_: Plan diff, drift

**Untested Dependency**:
A Critical Dependency whose Dependency Status is Untested.
_Avoid_: New drift

**Resilience Check**:
The pull-request check that reports Runbook Diffs and Untested Dependencies for a proposed infrastructure change.
_Avoid_: Drift check

**Policy**:
A named, versioned check, written as code, that a rules engine evaluates against the proposed graph and the service catalog; it declares a severity of advisory or gating.
_Avoid_: Rule (unqualified), lint

**Policy Finding**:
One Policy's result for one proposed change; it inherits the Policy's severity.
_Avoid_: Violation, warning

**Assessment**:
The Resilience Check's result for one proposed change: the comment, its Policy Findings, and whether it gates (fails the check because a Policy Finding is gating). Recoverable assesses a change in `core.check.assess`; the command only prints, posts and exits.
_Avoid_: Check result, verdict

## Change cost forecast

**Change Risk Tier**:
How likely a proposed infrastructure change is to fail, scored Low, Medium or High by the versioned `change-risk-tier` Policy from the change's planned resource changes and its signals (such as a replace or delete of a stateful Component). Advisory: it never gates.
_Avoid_: Risk score, risk level, change risk (unqualified)

**Failure Scenario**:
One of three ways a failed change could play out for a Business Service (contained, likely, bad), each with a duration and a low–high cost range.
_Avoid_: Outcome, case, incident scenario

**Cost at Risk**:
The low–high money range a change puts at risk: the expected cost over the Failure Scenarios weighted by the Change Risk Tier, and the worst case. Always shown beside the minutes beyond Impact Tolerance, never in place of them.
_Avoid_: Cost (unqualified), loss, price of failure

**Change Forecast Record**:
The Evidence Ledger record, appended when a Terraform pull request merges, that carries its forecast: the Change Risk Tier and its signals, the Failure Scenarios, Cost at Risk and the inputs they came from.
_Avoid_: Forecast record (lowercase in prose), prediction log

**Hypothetical Record**:
A hand-written Experiment Record for a mitigation nobody has built, kept in `what-if/` and never in the Evidence Ledger. It is laid over the ledger to forecast what the mitigation would save, and its duration is labelled `hypothetical`.
_Avoid_: Fake record, simulated evidence, what-if evidence

## Recoverable's own reliability

**Pipeline SLO**:
A service-level objective on Recoverable's own pipeline, not the sample app, with an SLI, a target, a window and an error budget.
_Avoid_: Impact Tolerance (a different concept), SLA
