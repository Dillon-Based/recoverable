# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- Primary: hiring visitors, meaning recruiters and engineering managers who arrive from [heffernan.dev](https://heffernan.dev/) or the README. They need to grasp quickly what Dillon Heffernan built and which decisions Dillon owned.
- Secondary: a resilience engineer operating the tool, checking Coverage, what is Failing or Stale, and what to do next. The pages stay a truthful working tool, so hiring visitors see it as that engineer would.

## Product Purpose

Recoverable measures whether a system can recover from a failure within its Impact Tolerance, and keeps auditable evidence of the answer. It is also a portfolio piece.

The published pages succeed when a hiring visitor understands what Recoverable does and sees enough evidence to want a first hiring conversation.

## Positioning

Every claim is backed by a record: Experiments inject faults into a deployed estate while Probes measure Disruption Duration, the results are appended to an Evidence Ledger in git, and Runbooks and reports are derived from the dependency graph and that ledger.

## Operating Context

- GitHub Pages publishes one site: the TypeScript dashboard at the root and a Jinja report at `report/`, both from one `site-data.json` export.
- Dashboard views: Overview, Dependency graph, Control status and Forecasts.
- The pages sit alongside the repository README and the pull request comment from the Resilience Check.

## Capabilities and Constraints

- Static site. Every request is a GET from the page's own origin, which a smoke test asserts, so fonts and other assets are self-hosted.
- Output is deterministic for a given commit and `--as-of` time.
- `GLOSSARY.md` fixes the domain terms used in the interface.
- A hypothetical figure is labelled as hypothetical, never shown as measured.

## Brand Commitments

- The product keeps the name Recoverable.
- It is a named room in heffernan.dev: the dashboard and the report share that site's design system and link back to it and to Dillon Heffernan by name.
- The styling is an extension of heffernan.dev. The source of truth is `DESIGN.md` in the `heffernan_dev` repository (locally `~/Code/heffernan_dev`), with its stylesheets and self-hosted fonts.

## Evidence on Hand

- Evidence Ledger records under `evidence/`, including live demo records.
- The published dashboard and report: https://dillon-based.github.io/recoverable/
- The figures and sample Resilience Check output in `README.md`.
- No users, testimonials or adoption figures exist, so none may be implied.

## Product Principles

- Show the evidence behind a claim: the figure, what it measures and the record it came from.
- Lead with what a first-time visitor needs, and keep the detail an engineer needs within reach.
- State gaps plainly. Failing, Stale, Untested and No Evidence are findings, not things to soften.
- Use the glossary's terms consistently.

## Accessibility & Inclusion

- Text meets WCAG AA contrast (4.5:1), checked by `dashboard/test/contrast.test.ts`.
- Status marks differ in shape as well as colour, so status never rests on colour alone.
