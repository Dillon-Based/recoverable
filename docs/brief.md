# Recoverable — Project Brief

Dec 6, 2026 · @Dillon · revised Dec 7, 2026 to use the terms in [GLOSSARY.md](../GLOSSARY.md)

## Executive summary

Recoverable turns real infrastructure state into recovery Runbooks, proves them with automated fault injection, and records the results as audit evidence. It reads Terraform and the live environment, builds a dependency graph for each important Business Service, generates Runbooks, runs Experiments against the Components each Business Service depends on, and maps every Result to Controls (NIST CSF 2.0, DORA, UK PRA/FCA).

It is a portfolio project. The goal is a working, demoable tool that shows the skills in operational-resilience platform roles: IaC fluency, runtime discovery, resilience testing, and compliance as a byproduct of the pipeline.

Domain terms are defined in [GLOSSARY.md](../GLOSSARY.md). Key decisions are recorded in [docs/adr](./adr).

## Problem statement

Most recovery plans are hand-written documents that drift from reality with every deploy. Regulators now expect firms to map important business services to their dependencies, set impact tolerances, and test against severe but plausible scenarios. Static plans cannot keep up with that.

- **Plans go stale.** A hot patch or new dependency changes the system, but the runbook stays the same.
- **Plans go untested.** Tabletop exercises and annual DR failovers show what should happen, not what does.
- **Evidence is manual.** Audit prep means screenshots, spreadsheets and interviews, assembled after the fact.
- **Agility looks risky.** Fast changes feel like a compliance threat because nothing records their resilience impact automatically.

## Proposed solution

Recoverable is a pipeline of six components. Each one feeds the next, and the Resilience Check closes the loop on every infrastructure change.

&#91;embedded content: Recoverable architecture · 6 components, 1 CI loop\]

The dependency graph is the single source of truth. Runbooks, Experiments and evidence all derive from it, and each Terraform PR re-runs the Resilience Check.

| Component | What it does | Output |
| --- | --- | --- |
| Discovery | Reads Terraform for Components and Declared Dependencies, OpenTelemetry traces for Observed Dependencies, and AWS Resource Explorer to find Unmanaged Resources | Dependency graph + Unmanaged Resource list + Discovery Record |
| Service catalog | `services.yaml` declares each Business Service's entry point, Probe and Impact Tolerance, plus any non-critical Dependencies with a reason | Business Service definitions |
| Runbook generator | Walks the graph per Business Service and fills per-Component templates, pulling last-tested data from the Evidence Ledger | Markdown Runbook per Business Service |
| Chaos runner | Runs one Experiment per Component that has a Critical Dependency, probing every Business Service that depends on it, and measures Disruption Duration | Results vs. Impact Tolerance |
| Evidence Ledger | Writes a Discovery Record or Experiment Record per run, mapped to Controls through a Control Map | Queryable audit trail |
| Resilience Check | On a Terraform PR, reads `terraform plan -json`, regenerates Runbooks, and comments on Runbook Diffs and Untested Dependencies | PR comment (non-blocking) |

**Key difference:** Runbooks are facts derived from state, so they cannot drift. A Runbook is a pure function of the graph and the Evidence Ledger and is never edited by hand. An LLM may polish wording, but every Dependency, Impact Tolerance and recovery step comes from deterministic code.

## Target users and goals

**Primary audience:** hiring managers and interviewers for platform, SRE and operational-resilience roles, especially in financial services.

**Modeled users** (the personas the tool is designed for):

- **Platform / SRE engineer:** wants Runbooks that stay current without extra work, and PR feedback before a change weakens resilience.
- **Resilience / risk lead:** needs Impact Tolerances tested and a Coverage number to report upward.
- **Auditor or examiner:** wants evidence tied to specific Controls, retrievable on demand.

**Goals and success metrics**

| Goal | Metric | Target |
| --- | --- | --- |
| Runbooks match reality | Runbook regenerates cleanly from state | 100% of declared Business Services |
| Runbooks are proven | Coverage: Critical Dependencies whose status is Passing (latest Result within 90 days) | ≥ 80% in demo |
| Evidence is automatic | Discovery runs and Experiments that produce a Control-mapped record | 100% |
| Change stays fast | Resilience Check time on a Terraform PR | < 2 minutes |
| Portfolio impact | Demo GIF + README walkthrough | Viewable in under 3 minutes |

## MVP scope

The MVP ships in three weekend increments. Each one is demoable on its own.

**Core features**

1. **Weekend 1 — Map and plan**
   - Sample payments app in Terraform on AWS: API, payments service, ledger service, Postgres, Redis, and a stubbed card network (a Third-Party Component)
   - `services.yaml` with two Business Services, "Make a payment" and "View balance", each with a Probe and an Impact Tolerance in seconds, clearly labeled as scaled for the demo
   - Discovery from Terraform state (Declared Dependencies), OpenTelemetry traces (Observed Dependencies) and Resource Explorer (Unmanaged Resources); Observed Dependencies with no Declared counterpart are flagged as hidden couplings
   - Markdown Runbook per Business Service, generated from the graph
2. **Weekend 2 — Prove it**
   - One Experiment per target Component (instance kill, DB failover, latency, dependency outage), probing every Business Service that depends on it ([ADR 0002](./adr/0002-experiments-target-components.md))
   - Probes are synthetic transactions between dedicated synthetic accounts, tagged so the ledger can exclude them
   - Disruption Duration runs from the first failed Probe to the first of three consecutive successes; a Result passes if it is within the Business Service's Impact Tolerance
   - Each Experiment aborts and rolls back at 2× the strictest affected Impact Tolerance, or after 10 minutes at most; only demo-tagged resources can be targeted
   - Runbooks regenerate with "last tested" data from the Evidence Ledger
3. **Weekend 3 — Close the loop**
   - Evidence Ledger with a Control Map: Discovery Records → NIST CSF 2.0 `ID.AM`; Experiment Records → `RC.RP` and DORA testing articles, plus DORA third-party articles when the target is a Third-Party Component
   - GitHub Action Resilience Check that comments on Terraform PRs with Runbook Diffs and Untested Dependencies; it never injects faults
   - Static HTML report: Coverage, Impact Tolerance vs. measured Disruption Duration, Concentration Risk (with Third-Party Components shown separately)

**Out of scope for MVP**

- Multi-cloud or multi-account discovery
- A web UI beyond the static report
- Production-grade auth, RBAC or multi-tenancy
- Threat-led penetration testing (DORA TLPT)
- Real regulator reporting formats
- Running Experiments in CI (only `make demo` or a manually triggered workflow runs them)
- Per-Component RTOs

**MVP success criteria**

- [ ] `make demo` stands up the stack, generates Runbooks and runs all Experiments from a clean checkout
- [ ] A PR that adds Redis triggers a Resilience Check comment naming Redis as an Untested Dependency
- [ ] Every Experiment produces an Experiment Record, and Runbooks regenerate to show it
- [ ] The demo includes at least one Failing Result (e.g. Redis with no fallback)
- [ ] README includes a 3-minute GIF of the full loop
- [ ] Full teardown leaves no billable AWS resources

## Post-MVP vision

- **Examiner agent:** answers questions like "how does payments recover from a region loss?" with links to Runbooks and Evidence Ledger records.
- **Cyber scenarios:** ransomware restore from immutable backups, fleet-wide secret rotation, certificate expiry, rollback of a compromised library.
- **Vendor exit tests:** run a slice of the workload on a secondary provider to test DORA-style exit strategies.
- **Impact Tolerances as SLOs:** burn-rate alerts that warn before a tolerance is breached.
- **Game-day mode:** a timed drill that includes drafting the regulator incident notification.
- **Pluggable Frameworks:** FFIEC, Basel and U.S. Interagency Sound Practices alongside NIST CSF and DORA.
- **Per-Component RTOs** as optional technology targets beneath Impact Tolerance.

## Technical considerations

The default target is a small AWS footprint that is torn down between demos. A local kind cluster with Chaos Mesh is the zero-cost fallback.

| Area | Default choice | Alternative |
| --- | --- | --- |
| Infrastructure | Terraform, AWS ECS Fargate + RDS Postgres + ElastiCache | kind cluster + Helm |
| Fault injection | AWS Fault Injection Service (FIS) | Chaos Mesh |
| Runtime discovery | OpenTelemetry service graph (Observed Dependencies) + AWS Resource Explorer (Unmanaged Resources only) | Kubernetes API + OpenTelemetry |
| Core language | Python 3.12 | — |
| Graph | networkx | Neo4j (post-MVP) |
| Templates | Jinja2 → Markdown | — |
| CI | GitHub Actions | — |
| Evidence store | JSON Lines in the repo, one file per run | SQLite |

**Architecture principles**

- Deterministic core: Discovery, graph, Runbooks and the Control Map are plain code and data with tests. LLMs only touch wording.
- Runbooks and evidence are files in Git, so diffs and history come for free.
- Every Experiment has a blast-radius limit (one Component), an abort condition and an Experiment Record.
- Every Dependency is critical unless `services.yaml` marks it non-critical with a reason ([ADR 0001](./adr/0001-dependencies-critical-by-default.md)).
- Control Maps live in data files, so adding a Framework means adding a YAML file, not code.

## Constraints, risks and open questions

**Constraints**

- Solo build, about three weekends of effort
- Personal AWS account; spend should stay small, with full teardown after each session
- Built entirely outside work, with no employer code or data

**Assumptions**

- A synthetic sample app is credible enough to demonstrate the approach
- Interviewers value the closed loop (Runbook → Experiment → evidence → PR feedback) more than breadth

**Risks**

| Risk | Mitigation |
| --- | --- |
| AWS costs creep from idle RDS or ElastiCache | Teardown in `make demo-down`; budget alert; local kind fallback |
| FIS setup takes longer than expected | Start Weekend 2 with Chaos Mesh locally, add FIS after |
| Scope creep into a full product | Hold to the MVP checklist; park ideas in Post-MVP |
| Control mappings read as hand-wavy | Map only a few Controls, each with a one-line rationale in the Control Map |

**Resolved questions** (Dec 7, 2026)

- Core language: **Python 3.12.**
- Weekend 1 target: **AWS-first**; kind + Chaos Mesh is the fallback.
- Repo visibility: **public from day one.**
- Runtime sources: **both, each with a narrow job.** OpenTelemetry supplies Observed Dependencies; Resource Explorer only finds Unmanaged Resources.

## Next steps

- [x] Answer the open questions above
- [x] Export this brief to Markdown as `docs/brief.md`
- [ ] Hand off to the BMAD PM agent to produce the PRD
- [ ] Hand off to the Architect agent for the architecture doc, then shard into stories

**PM handoff prompt**

```markdown
This project brief describes Recoverable, a portfolio tool that generates recovery Runbooks from Terraform and runtime state, validates them with automated fault injection, and records Control-mapped audit evidence. Please start in PRD generation mode: review docs/brief.md, use the terms in GLOSSARY.md exactly, and treat the ADRs in docs/adr as settled. Draft the PRD section by section. Keep the MVP to the three-weekend scope and treat Post-MVP items as future epics.
```
