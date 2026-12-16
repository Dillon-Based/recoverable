---
version: 1
slug: "dashboard-src-render-ts"
primary_target: "dashboard/src/render.ts"
related_targets: ["templates/report/report.html.j2"]
---

# Recoverable published site (dashboard and report)

Mode: read (working views behave as operate). Build path: code-led. Sketch: `.impeccable/mocks/decision/tolerance.html`.
World: established, heffernan.dev's `DESIGN.md` ("The Engraved Lobby"). Scope: all four views and the report may be restructured.

## Job and audience
Recruiters and engineering managers from heffernan.dev need to see what Recoverable found, what fixing it is worth and which calls Dillon made. A resilience engineer still uses every view as a tool.

## Views
- Tolerance (was Overview): headline and one sentence on what Recoverable does, the drawing of recovery times against Impact Tolerance, the fix's value, the four decisions, then each Business Service's dependencies and status, Concentration Risks, Third-Party Components, pipeline SLOs.
- Changes (was Forecasts): the fallback comparison first, then what each merged change puts at risk.
- Graph and Controls: same jobs in the site's style.
- Report: a printed register of the same facts.

## States
No breach: the headline says so. Untested: a named gap, no bar. Stale: marked. No fallback: no dashed bar and no saving. Assumed and hypothetical figures are always labelled.

## Decision plaques
Four, together on the Tolerance view under the saving, cost first: cost of a change, chaos engineering, ports and adapters, semantic testing. The user chose the topics and approved the wording (`DECISIONS` in `dashboard/src/render.ts`). No plaques on other views.

## Direction contract
THESIS: recovery is a line you either make or cross; draw it. Refuses the KPI-card dashboard.
OWN-WORLD: ivory and lacquer black, engraved double rules, ziggurat plinths, Bodoni figures, Garamond prose, Josefin labels; square, flat.
STORY: one failure runs past the line; a fallback would bring it inside; that is worth a stated, assumed sum; here are the calls behind it.
FIRST VIEWPORT: masthead (views left, Recoverable centre, heffernan.dev and theme right), headline and one sentence, tolerance drawing full width, saving frame below, then the decisions.
FORM: the tolerance line, position 2 of the ordered list; seed:765dd9a78b4050e6
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
