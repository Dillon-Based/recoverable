---
name: Recoverable
description: A named room in heffernan.dev's Engraved Lobby, where recovery times are drawn against a line.
colors:
  ivory: "#f3ecdc"
  ink: "#17140f"
  sepia: "#4a3f2e"
  bronze: "#6e5022"
  gilt: "#a8874c"
  gold: "#c9a45c"
  pale-gold: "#e3c88d"
  oxblood: "#8c2a1f"
  umber: "#7a4a00"
  lacquer: "#0c0c0e"
  night: "#101013"
  night-ink: "#ece4d2"
  night-muted: "#bfb5a2"
  night-lacquer: "#2a251c"
  night-failing: "#ff9d8f"
  night-stale: "#f2b85b"
typography:
  headline:
    fontFamily: "Bodoni Moda, Didot, serif"
    fontSize: "clamp(2.2rem, 4vw, 3.4rem)"
    fontWeight: 400
    lineHeight: 1.1
    letterSpacing: "0.01em"
  title:
    fontFamily: "Bodoni Moda, Didot, serif"
    fontSize: "clamp(1.6rem, 2.4vw, 2.1rem)"
    fontWeight: 400
    lineHeight: 1.1
  figure:
    fontFamily: "Bodoni Moda, Didot, serif"
    fontSize: "clamp(2.6rem, 6vw, 4.4rem)"
    fontWeight: 700
    lineHeight: 1.1
  body:
    fontFamily: "EB Garamond, Georgia, serif"
    fontSize: "1.125rem"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "Josefin Sans, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 700
    lineHeight: 1.4
    letterSpacing: "0.14em"
  code:
    fontFamily: "ui-monospace, Menlo, monospace"
    fontSize: "0.75rem"
    lineHeight: 1.4
rounded:
  none: "0"
spacing:
  inset-rule: "7px"
  bracket: "22px"
  bracket-narrow: "14px"
  section: "2.5rem"
  target: "44px"
components:
  case-frame:
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "1.6rem 1.75rem"
  decision-plaque:
    backgroundColor: "{colors.lacquer}"
    textColor: "{colors.ivory}"
    rounded: "{rounded.none}"
    padding: "1.6rem 1.75rem"
  filter-button:
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    padding: "0 1rem"
    height: "{spacing.target}"
  filter-button-pressed:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.ivory}"
  nav-link:
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    height: "{spacing.target}"
  table-head:
    textColor: "{colors.bronze}"
    typography: "{typography.label}"
  seeded-tag:
    textColor: "{colors.bronze}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    padding: "0.35rem 0.5rem 0.2rem"
---

# Design System: Recoverable

## Overview

**Creative North Star: "The Engraved Lobby"**

Recoverable is a named room in heffernan.dev and takes that site's system: ivory and lacquer black, engraved double rules, ziggurat plinths and brackets, Bodoni figures, Garamond prose, Josefin labels, square and flat. heffernan.dev's `DESIGN.md` is the source of that world. This file records how it carries into a working tool and what Recoverable adds.

The room's own idea is that recovery is a line you either make or cross, so it is drawn. Dependencies are ledger rows, each with a bar on a shared time scale and one ink rule standing at the Impact Tolerance. The pages are denser than the portfolio: ruled rows, registers, tables and record identifiers, with the figures and the calls behind them set in the portfolio's frames and plaques.

**Inherited from heffernan.dev:** the palette of ivory, ink, sepia, bronze, gilt, gold and lacquer in two themes; the three type families and monospace for code; square corners; no shadows; the inset second outline; the three-bar plinth; stepped corner brackets; the decision plaque; 44px targets and a 2px accent focus outline; the theme toggle that remembers its choice; self-hosted fonts.

**Added here:** failing and stale colours, status marks paired with words, the tolerance drawing and its line, the hypothetical dashed treatment, tables that stack on narrow screens, a pressed-state filter button, and a self-contained printable report.

**Not carried over:** the portal, sunburst, fluting, lozenges, monogram, ledger leaders and closing black wall. Section heads here are left-aligned, not centred.

**Key Characteristics:**
- Two full themes, with gold as line and text rather than fill.
- One tolerance line per Business Service, on one time scale shared by all of them.
- Findings (Failing, Stale, Untested, No Evidence) stated in word and shape as well as colour.
- Assumed, seeded and hypothetical figures labelled where they appear.

## Colors

The portfolio's warm ivory, ink, bronze and gold, with two status colours that appear only where something is wrong or out of date.

### Primary
- **Bronze** (`bronze`): links, passing bars, headline figures, plinths, brackets, case-frame borders, table heads and the focus outline by day.
- **Gilt** (`gilt`): the light theme's line colour: row rules, the inner outline of frames, link underlines, filter button borders, the current view's underline and text selection.

### Secondary
- **Gold** (`gold`): plaque borders in both themes and the night theme's line colour.
- **Pale Gold** (`pale-gold`): the plaque heading, and the accent by night.

### Tertiary
- **Oxblood** (`oxblood`) / **Coral** (`night-failing`): Failing. The bar that runs past the line and its figure, the Failing mark and word, an exhausted SLO budget, the load error and the graph's Failing ring.
- **Umber** (`umber`) / **Amber** (`night-stale`): Stale and Lapsed marks and words, and a low SLO budget.

### Neutral
- **Ivory** (`ivory`) and **Night** (`night`): the page in each theme.
- **Ink** (`ink`) and **Night Ink** (`night-ink`): text, the tolerance line, graph nodes and the pressed filter.
- **Sepia** (`sepia`) and **Night Muted** (`night-muted`): captions, dates, Untested and No Evidence, graph edges. The night value here is a step dimmer than the portfolio's.
- **Lacquer** (`lacquer`) and **Night Lacquer** (`night-lacquer`): decision plaques, with ivory text in both themes.

### Named Rules
**The Red Means Past Rule.** The failing colour is for something failing or past a limit. It is never decoration or emphasis.

**The Shape Before Colour Rule.** Every status carries its word and a mark of a distinct shape (tick, cross, clock, ring), and graph rings differ in width and style. Colour is never the only carrier.

**The Two Lights Rule.** Components use role tokens (`--bg`, `--fg`, `--muted`, `--accent`, `--line`, `--failing`, `--stale`), each with a day and a night value. The dashboard uses the visitor's saved theme, else the system's.

## Typography

**Display Font:** Bodoni Moda (with Didot, serif)
**Body Font:** EB Garamond (with Georgia, serif)
**Label Font:** Josefin Sans (with system-ui, sans-serif)

**Character:** the portfolio's three voices at working-tool sizes. Bodoni states the finding and the figure, Garamond explains it, Josefin labels columns, controls and Components.

### Hierarchy
- **Headline** (400, clamp 2.2–3.4rem, 1.1): one per view, left-aligned over the plinth. On the Tolerance view it is a sentence that reports the result.
- **Title** (400, clamp 1.6–2.1rem, 1.1): Business Service and frame headings. Coverage and Concentration Risks use 1.4rem; SLO names 1.25rem.
- **Figure** (700, clamp 2.6–4.4rem, 1.1): the fallback's value in the accent. Coverage is 3.6rem, and row recovery times are 1.15rem with tabular numerals.
- **Body** (400, 1.125rem, 1.55): running text, held to 62–75ch. Tables are 1rem with tabular numerals.
- **Label** (700, 0.75rem, 0.14em, uppercase): column heads and Component names (0.8rem). Navigation is 0.8rem tracked 0.2em.
- **Code** (0.75rem): record identifiers, which wrap anywhere rather than overflow.

### Named Rules
**The Three Voices Rule.** Bodoni, Garamond and Josefin only. Record identifiers are the one exception, in the system monospace.

**The Italic Qualifies Rule.** Italic Garamond marks what qualifies a figure: basis, scale, demo note, hypothetical row. Italic Bodoni is for a decision Dillon owned.

**The Units Keep Their Case Rule.** A figure inside an uppercase label stays in its own case, so "50 s" never becomes "50 S".

## Layout

A centred shell of `min(92%, 1280px)`, filling at least the viewport height. A three-column masthead (views, the Recoverable name, heffernan.dev and the theme toggle) sits over a single column of sections 2.5rem apart, closed by a double-ruled colophon. Below 860px the masthead stacks with the name first.

The four decision plaques sit two by two, and Coverage runs 1:2 beside Concentration Risks; both collapse to one column below 800px. SLO tiles fill columns of at least 15rem. The graph view puts a 22rem detail panel beside the canvas; below 900px the panel moves under the picker.

Dependency rows share one seven-column grid with the line's label above them. Below 1100px each row stacks, the track takes the full width and one tolerance rule runs behind the text.

Below 700px tables stop being tables: each row becomes a block between double rules and each cell is preceded by its column name, with the header row hidden visually but kept for readers. Above that width a table scrolls inside its own focusable, labelled region. The Controls register reflows at the same point.

### The report
The report is one self-contained HTML file in a 56rem column, stacking below 34rem in the same way as the dashboard's tables. It loads no stylesheet or font: it names the three families and falls back to installed faces, so its appearance depends on the reader's machine. It follows the system colour scheme on screen, prints in the light theme with its navigation hidden, and has a centred title over an italic coverage line and a bronze double rule. It has no plinths, brackets, plaques or theme toggle.

## Elevation & Depth

Flat, as on heffernan.dev: no shadows, blur or glow. A frame is a 1px accent border with a 1px line outline inset 7px. A plaque is the same construction in gold on lacquer and stands forward by its ground. Section boundaries are 3px double rules. The graph's selected node takes a flat translucent square behind it.

### Named Rules
**The Engraved, Not Raised Rule.** If something needs to stand forward, give it another rule or a darker ground.

## Shapes

Square corners everywhere. Two ziggurat forms repeat: a three-bar plinth (7rem wide, bars of 34%, 67% and 100%) under the view headline and frame headings, and stepped brackets on the top corners of the frames that hold the money (22px, 14px below 700px). Graph nodes are squares sized by Blast Radius. A lower-bound bar ends in a point. A hypothetical is dashed. Under forced colours the brackets are dropped for a 3px border and bars are drawn in the system text colour.

## Components

### Tolerance drawing (signature)
Each Business Service has a head (name, latest Disruption Duration, Impact Tolerance and its basis) over a double accent rule, then one row per Dependency: name, mark, status, bar, recovery, date, record link.
- **Scale:** one for all services, with 8% of room past the longest figure.
- **Line:** a 2px ink rule at the tolerance, labelled once above the rows.
- **Bars:** 1.1rem, accent; failing colour when past the line; hatched when Stale; pointed when the figure is a lower bound.
- **Hypothetical row:** italic name, dashed outline bar, regular-weight figure and the words that no Experiment has measured it.
- **Untested:** no bar; "no recovery" in muted italic.
- **Access:** the bar is hidden from readers, and the number beside it carries the value.

### Decision plaque
Inherited. Lacquer ground, ivory text, gold border and inset outline. A pale gold Josefin topic, then the decision in italic Bodoni at 1.5rem, then a Garamond note under a lacquer-line rule saying what was turned down or how it holds. Four sit together on the Tolerance view under the heading "Decisions I owned", which has its own plinth. No other view carries one.

### Entrance\nAdded. A whole frame that is a button, three in a row under the opening on the Tolerance view and one column below 800px. A tracked Josefin view name with an arrow, a Bodoni line saying what is inside, and an italic muted figure or summary from the export. Hover fills with the panel tone; focus takes the 2px accent outline.\n\n### Case frame
The bordered and inset-outlined container for the fallback value, comparisons, forecasts, third parties, SLOs, figures, control groups and graph detail. Padding 1.6rem by 1.75rem. Brackets only on the fallback value, fallback comparison and forecast frames.

### Buttons
- **Filters and Component picker:** square, 44px high, 1px line border, tracked Josefin capitals. Pressed is ink ground with ivory text.
- **Navigation and theme toggle:** borderless tracked capitals with 44px targets; hover to accent; the current view underlined in the line colour. The toggle is a half-filled circle and the name of the theme it switches to.
- **Focus:** 2px accent outline offset 3px.

### Tables
Line-ruled rows, tracked accent column heads over a double accent rule, tabular numerals, money in Bodoni.

### Registers
Coverage risks and Control status are ruled lists: a row per item with a line-coloured top rule, a tracked or plain identifier, a mark and word, a date and an expandable record list.

### Honesty labels
A stand-in or hypothetical statement is a paragraph in a 1px dashed accent border. Seeded data carries a small bordered tag reading "Seeded". An SLO bar is a 6px line-bordered track filled with the accent, with the flag written out when low or exhausted.

### Motion
One moment: a view-transition cross-fade on theme change, at the browser's default timing, skipped under reduced motion.

## Do's and Don'ts

### Do:
- **Do** use the role tokens so every component works in both themes; give any new colour a value in each, and in the report.
- **Do** draw a duration as a bar against the same tolerance rule, with its number beside it.
- **Do** keep every figure next to what it measures, its basis and, where there is one, its record.
- **Do** label assumed, seeded, stand-in and hypothetical figures where they appear.
- **Do** state a gap (Untested, No Evidence, no cost recorded) as a finding.
- **Do** keep every asset on the page's own origin.

### Don't:
- **Don't** use shadows, rounded corners or a fourth type family.
- **Don't** fill a light-theme block with gold.
- **Don't** rest status on colour alone.
- **Don't** draw a bar for something unmeasured, or a hypothetical as a solid one.
- **Don't** turn these findings into a row of KPI cards.
- **Don't** treat the report's installed-font fallback as licence to set dashboard headings in a system face.
