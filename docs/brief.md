# Recoverable — Project Brief

Dec 6, 2026 · @Dillon

## Executive summary

Recoverable turns real infrastructure state into recovery plans, proves them with automated fault injection, and records the results as audit evidence. It reads Terraform and the live environment, builds a dependency graph for each important business service, generates runbooks, runs chaos experiments against each critical dependency, and maps every result to resilience controls (NIST CSF 2.0, DORA, UK PRA/FCA).

It is a portfolio project. The goal is a working, demoable tool that shows the skills in operational-resilience platform roles: IaC fluency, runtime discovery, resilience testing, and compliance as a byproduct of the pipeline.

## Problem statement

Most recovery plans are hand-written documents that drift from reality with every deploy. Regulators now expect firms to map important business services to their dependencies, set impact tolerances, and test against severe but plausible scenarios. Static plans cannot keep up with that.

- **Plans go stale.** A hot patch or new dependency changes the system, but the runbook stays the same.
- **Plans go untested.** Tabletop exercises and annual DR failovers show what should happen, not what does.
- **Evidence is manual.** Audit prep means screenshots, spreadsheets and interviews, assembled after the fact.
- **Agility looks risky.** Fast changes feel like a compliance threat because nothing records their resilience impact automatically.

## Proposed solution

Recoverable is a pipeline of six components. Each one feeds the next, and the CI drift check closes the loop on every infrastructure change.

&#91;embedded content: Recoverable architecture · 6 components, 1 CI loop\]

The dependency graph is the single source of truth; runbooks, experiments and evidence all derive from it, and each Terraform PR re-runs the pipeline.

| Component | What it does | Output |
| --- | --- | --- |
| Discovery | Reads `terraform show -json`, the AWS or Kubernetes APIs, and an OpenTelemetry service graph; flags resources running outside IaC | Dependency graph + drift list |
| Service catalog | `services.yaml` declares important business services, their entry points, impact tolerance and RTO | Service definitions |
| Plan generator | Walks the graph per service and fills per-resource templates | Markdown runbook per service |
| Chaos runner | Generates one experiment per critical dependency edge, runs it, and times recovery with a synthetic probe | Measured recovery time vs. tolerance |
| Evidence ledger | Writes a JSON record per run, mapped to control IDs | Queryable audit trail |
| CI drift check | On a Terraform PR, regenerates plans, diffs them, and comments on new or untested dependencies | PR comment |

**Key difference:** plans are facts derived from state, so they cannot drift. An LLM may polish wording, but every dependency, RTO and recovery step comes from deterministic code.

## Target users and goals

**Primary audience:** hiring managers and interviewers for platform, SRE and operational-resilience roles, especially in financial services.

**Modeled users** (the personas the tool is designed for):

- **Platform / SRE engineer:** wants recovery plans that stay current without extra work and PR feedback before a change weakens resilience.
- **Resilience / risk lead:** needs impact tolerances tested and a coverage number to report upward.
- **Auditor or examiner:** wants evidence tied to specific controls, retrievable on demand.

**Goals and success metrics**

| Goal | Metric | Target |
| --- | --- | --- |
| Plans match reality | Runbook regenerates cleanly from state | 100% of declared services |
| Plans are proven | Critical dependency edges with a passing experiment in last 90 days | ≥ 80% coverage in demo |
| Evidence is automatic | Runs that produce a control-mapped ledger record | 100% |
| Change stays fast | CI drift check time on a Terraform PR | < 2 minutes |
| Portfolio impact | Demo GIF + README walkthrough | Viewable in under 3 minutes |

## MVP scope

The MVP ships in three weekend increments. Each one is demoable on its own.

**Core features**

1. **Weekend 1 — Map and plan**
   - Sample payments app in Terraform: API, payments service, ledger service, Postgres, Redis, stubbed card network
   - `services.yaml` with two important business services: "Make a payment" and "View balance"
   - Discovery from Terraform state plus one runtime source; drift list for unmanaged resources
   - Markdown runbook per service, generated from the graph
2. **Weekend 2 — Prove it**
   - One experiment per critical dependency edge (instance kill, DB failover, latency, dependency outage)
   - Synthetic probe measures time to recover and compares it with the service's impact tolerance
   - Results written back into the runbook as "last tested" data
3. **Weekend 3 — Close the loop**
   - Evidence ledger with control mapping (NIST CSF 2.0 `ID.AM`, `RC.RP`; DORA testing and third-party articles)
   - GitHub Action that comments on Terraform PRs with plan diffs and untested dependencies
   - Static HTML report: test coverage, plan vs. actual recovery, concentration risk

**Out of scope for MVP**

- Multi-cloud or multi-account discovery
- A web UI beyond the static report
- Production-grade auth, RBAC or multi-tenancy
- Threat-led penetration testing (DORA TLPT)
- Real regulator reporting formats

**MVP success criteria**

- [ ] `make demo` stands up the stack, generates plans and runs all experiments from a clean checkout
- [ ] A PR that adds Redis triggers a drift comment naming the untested dependency
- [ ] Every experiment produces a ledger record and updates its runbook
- [ ] README includes a 3-minute GIF of the full loop
- [ ] Full teardown leaves no billable AWS resources

## Post-MVP vision

- **Examiner agent:** answers questions like "how does payments recover from a region loss?" with links to runbooks and ledger records.
- **Cyber scenarios:** ransomware restore from immutable backups, fleet-wide secret rotation, certificate expiry, rollback of a compromised library.
- **Vendor exit tests:** run a slice of the workload on a secondary provider to test DORA-style exit strategies.
- **Impact tolerances as SLOs:** burn-rate alerts that warn before a tolerance is breached.
- **Game-day mode:** a timed drill that includes drafting the regulator incident notification.
- **Pluggable control maps:** FFIEC, Basel and U.S. Interagency Sound Practices alongside NIST CSF and DORA.

## Technical considerations

The default target is a small AWS footprint that is torn down between demos. A local kind cluster with Chaos Mesh is the zero-cost fallback.

| Area | Default choice | Alternative |
| --- | --- | --- |
| Infrastructure | Terraform, AWS ECS Fargate + RDS Postgres + ElastiCache | kind cluster + Helm |
| Fault injection | AWS Fault Injection Service (FIS) | Chaos Mesh |
| Runtime discovery | AWS Resource Explorer / Config + OpenTelemetry service graph | Kubernetes API + OpenTelemetry |
| Core language | Python 3.12 | TypeScript |
| Graph | networkx | Neo4j (post-MVP) |
| Templates | Jinja2 → Markdown | — |
| CI | GitHub Actions | — |
| Evidence store | JSON Lines in the repo, one file per run | SQLite |

**Architecture principles**

- Deterministic core: discovery, graph, plans and control mapping are plain code with tests. LLMs only touch wording.
- Plans and evidence are files in Git, so diffs and history come for free.
- Every experiment has a blast-radius limit, an abort condition and a ticket-style record.
- Control mappings live in data files, so adding a framework means adding a YAML file, not code.

## Constraints, risks and open questions

**Constraints**

- Solo build, about three weekends of effort
- Personal AWS account; spend should stay small, with full teardown after each session
- Built entirely outside work, with no employer code or data

**Assumptions**

- A synthetic sample app is credible enough to demonstrate the approach
- Interviewers value the closed loop (plan → test → evidence → PR feedback) more than breadth

**Risks**

| Risk | Mitigation |
| --- | --- |
| AWS costs creep from idle RDS or ElastiCache | Teardown in `make demo-down`; budget alert; local kind fallback |
| FIS setup takes longer than expected | Start Weekend 2 with Chaos Mesh locally, add FIS after |
| Scope creep into a full product | Hold to the MVP checklist; park ideas in Post-MVP |
| Control mappings read as hand-wavy | Map only a few controls, each with a one-line rationale |

**Open questions**

- Python or TypeScript for the core?
- AWS-first or local-first for Weekend 1?
- Public GitHub repo from day one, or publish at the end?
- Which second runtime source matters most: OpenTelemetry traces or cloud APIs?

## Next steps

- [ ] Answer the open questions above
- [ ] Export this brief to Markdown as `docs/brief.md` in a new repo
- [ ] Hand off to the BMAD PM agent to produce the PRD
- [ ] Hand off to the Architect agent for the architecture doc, then shard into stories

**PM handoff prompt**

```markdown
This project brief describes Recoverable, a portfolio tool that generates recovery plans from Terraform and runtime state, validates them with automated fault injection, and records control-mapped audit evidence. Please start in PRD generation mode: review the brief, work through the open questions with me, and draft the PRD section by section. Keep the MVP to the three-weekend scope and treat Post-MVP items as future epics.
```
