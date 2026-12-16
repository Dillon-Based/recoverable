import type {
  ComponentRisk,
  ControlView,
  DependencyView,
  FallbackPairView,
  FallbackSideView,
  FallbackView,
  ForecastCostView,
  ForecastPairView,
  ForecastView,
  MeasuredView,
  Money,
  ServiceBreach,
  SiteData,
  SloView,
} from "./generated/site-data";
import { componentDetail, LEDGER_URL, mountGraph, NO_COMPONENTS, type MountedGraph } from "./graph";

export type View = "overview" | "graph" | "controls" | "forecasts";
export interface RenderOptions {
  view?: View;
  /** Run Cytoscape without a canvas; for tests. */
  headless?: boolean;
}
type Navigate = (view: View) => void;

type Status = DependencyView["status"];

// Marks differ in shape as well as colour, so status never rests on colour alone.
export const STATUS_MARKS: Record<Status, string> = {
  Passing: "✓",
  Failing: "✕",
  Stale: "◷",
  Untested: "○",
};

function el<K extends keyof HTMLElementTagNameMap>(
  doc: Document,
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const node = doc.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export type ControlStatus = ControlView["status"];

export const CONTROL_MARKS: Record<ControlStatus, string> = {
  Evidenced: "✓",
  Lapsed: "◷",
  "No Evidence": "○",
};
export const CONTROL_STATUSES: ControlStatus[] = ["Evidenced", "Lapsed", "No Evidence"];
export const NO_CONTROLS = "No Controls in the export";

const VIEWS: [string, View][] = [
  ["Tolerance", "overview"],
  ["Changes", "forecasts"],
  ["Graph", "graph"],
  ["Controls", "controls"],
];

export const SITE_URL = "https://heffernan.dev/";
export const SOURCE_URL = "https://github.com/Dillon-Based/recoverable";

/** The views of the design brief. */
function rail(doc: Document, current: View, navigate?: Navigate): HTMLElement {
  const nav = el(doc, "nav", undefined, "rail");
  nav.setAttribute("aria-label", "Views");
  const list = el(doc, "ul");
  for (const [name, view] of VIEWS) {
    const active = view === current;
    const item = el(doc, "li", undefined, active ? "view active" : "view");
    if (navigate) {
      const button = el(doc, "button", name);
      button.type = "button";
      button.addEventListener("click", () => navigate(view));
      item.append(button);
    } else {
      item.textContent = name;
    }
    if (active) item.setAttribute("aria-current", "page");
    list.append(item);
  }
  nav.append(list);
  return nav;
}

function link(doc: Document, text: string, href: string): HTMLAnchorElement {
  const node = el(doc, "a", text);
  node.href = href;
  return node;
}

/** Names the theme it switches to; the choice is saved and read back before first paint (index.html). */
function themeToggle(doc: Document, changed?: () => void): HTMLButtonElement {
  const root = doc.documentElement;
  const dark = root.dataset.theme === "dark";
  const button = el(doc, "button", dark ? "Light" : "Dark", "theme-toggle");
  button.type = "button";
  button.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
  button.addEventListener("click", () => {
    const next = dark ? "light" : "dark";
    const apply = () => {
      root.dataset.theme = next;
      changed?.();
    };
    try {
      doc.defaultView?.localStorage.setItem("theme", next);
    } catch {
      // storage may be refused; the choice then lasts for this page
    }
    const still = doc.defaultView?.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (doc.startViewTransition && !still) doc.startViewTransition(apply);
    else apply();
  });
  return button;
}

function masthead(doc: Document, current: View, navigate?: Navigate): HTMLElement {
  const header = el(doc, "header", undefined, "masthead");
  const end = el(doc, "div", undefined, "masthead-end");
  end.append(link(doc, "heffernan.dev", SITE_URL), themeToggle(doc, navigate && (() => navigate(current))));
  header.append(rail(doc, current, navigate), el(doc, "p", "Recoverable", "brand"), end);
  return header;
}

function footer(doc: Document, data: SiteData | null): HTMLElement {
  const node = el(doc, "footer", undefined, "colophon");
  const links = el(doc, "p");
  links.append(
    link(doc, "Built by Dillon Heffernan", SITE_URL),
    link(doc, "Source and decision records", SOURCE_URL),
    link(doc, "Printable report", "report/"),
  );
  node.append(links);
  if (data) node.append(el(doc, "p", `Data as of ${day(data.as_of)}`));
  return node;
}

function detailPanel(doc: Document): HTMLElement {
  const detail = el(doc, "aside", undefined, "detail");
  detail.setAttribute("aria-label", "Detail");
  detail.append(el(doc, "h2", "Detail"), el(doc, "p", "Select a Component to see its detail.", "empty"));
  return detail;
}

function mount(
  root: HTMLElement,
  data: SiteData | null,
  content: HTMLElement[],
  current: View = "overview",
  navigate?: Navigate,
): void {
  const doc = root.ownerDocument;
  const main = el(doc, "main", undefined, "content");
  main.append(...content);
  const frame = el(doc, "div", undefined, `shell view-${current}`);
  const body = el(doc, "div", undefined, "body");
  body.append(main);
  if (current === "graph" && data) body.append(detailPanel(doc));
  frame.append(masthead(doc, current, navigate), body, footer(doc, data));
  root.replaceChildren(frame);
}

/** A date is the exported timestamp cut to its YYYY-MM-DD prefix. */
function day(recordedAt: string): string {
  return recordedAt.slice(0, 10);
}

function recordLink(doc: Document, id: string): HTMLAnchorElement {
  const link = el(doc, "a", id, "record-link");
  link.href = LEDGER_URL;
  link.target = "_blank";
  link.rel = "noopener";
  return link;
}

function figure(doc: Document, label: string, className: string): HTMLElement {
  const box = el(doc, "section", undefined, `figure ${className}`);
  box.setAttribute("aria-label", label);
  return box;
}

function riskList(doc: Document, risks: ComponentRisk[], empty: string): HTMLElement {
  if (risks.length === 0) return el(doc, "p", empty, "empty");
  const list = el(doc, "ul", undefined, "risks");
  for (const risk of risks) {
    const item = el(doc, "li", undefined, "risk");
    item.append(
      el(doc, "span", risk.component, "risk-component"),
      el(doc, "span", risk.business_services.join(", "), "risk-services"),
    );
    list.append(item);
  }
  return list;
}

function figuresStrip(doc: Document, data: SiteData): HTMLElement {
  const strip = el(doc, "div", undefined, "strip");
  const coverage = figure(doc, "Coverage", "coverage");
  coverage.append(
    el(doc, "h2", "Coverage"),
    el(doc, "p", data.coverage.text, "coverage-text"),
    el(doc, "p", "Critical Dependencies Passing", "coverage-unit"),
  );
  const risks = figure(doc, "Concentration Risks", "risks-figure");
  risks.append(
    el(doc, "h2", "Concentration Risks"),
    riskList(doc, data.concentration_risks, "No Concentration Risks"),
  );
  strip.append(coverage, risks);
  return strip;
}

export const HEADLINES = {
  none: "No recovery has been measured yet",
  inside: "Every measured recovery is inside the line",
  one: "One failure runs past the line",
} as const;
export const LEDE =
  "Recoverable injects faults into a deployed payment system, times each recovery against the Impact " +
  "Tolerance, the longest a service may be down, and keeps the record.";
export const DEMO_NOTE = "This is a demo estate: Experiments stand in for incidents, and none here is a real one.";
/** The decisions behind the project, in the owner's approved wording. */
export const DECISIONS = [
  {
    topic: "Cost of a change",
    decision: "Put a price on every change, beside the minutes past tolerance.",
    note: "Ranges, not single figures, from invented inputs for a demo estate. The cost informs a merge and never blocks it.",
  },
  {
    topic: "Chaos engineering",
    decision: "Prove recovery by breaking the system.",
    note: "Turned down: tabletop exercises and annual failovers, which show what should happen, not what does.",
  },
  {
    topic: "Ports and adapters",
    decision: "The core knows nothing about AWS.",
    note: "The logic stays pure and everything that talks to the outside sits at the edge. An import check in CI fails the build if that is broken, so the logic can be tested without an AWS account.",
  },
  {
    topic: "Semantic testing",
    decision: "Tests name the requirement they prove, and key answers are worked out twice.",
    note: "Many tests are tagged with their acceptance criterion. The graph answers are recomputed in Cypher and the ledger answers in SQL, and a mismatch fails the tests.",
  },
] as const;

/** Counts the Components whose latest recovery, for any Business Service, is longer than its Impact Tolerance. */
export function headline(data: SiteData): string {
  const measured = data.business_services.flatMap((service) =>
    service.dependencies.flatMap((dep) =>
      dep.recovery
        ? [{ component: dep.component, past: dep.recovery.seconds > service.impact_tolerance.seconds }]
        : [],
    ),
  );
  if (measured.length === 0) return HEADLINES.none;
  const past = new Set(measured.filter((m) => m.past).map((m) => m.component)).size;
  if (past === 0) return HEADLINES.inside;
  return past === 1 ? HEADLINES.one : `${past} failures run past the line`;
}

function decisions(doc: Document): HTMLElement {
  const section = el(doc, "section", undefined, "decisions");
  section.append(el(doc, "h2", "Decisions I owned"));
  const grid = el(doc, "div", undefined, "plaques");
  for (const d of DECISIONS) {
    const plaque = el(doc, "div", undefined, "plaque");
    plaque.append(el(doc, "h3", d.topic), el(doc, "p", d.decision), el(doc, "p", d.note, "plaque-note"));
    grid.append(plaque);
  }
  section.append(grid);
  return section;
}

/** The hypothetical with-fallback recovery of one Dependency, if the export has one. */
function hypothetical(data: SiteData, service: string, component: string): number | null {
  const pair = data.fallback?.with_fallback.pairs.find(
    (p) => p.business_service === service && p.component === component,
  );
  return pair && pair.contained.source.label === "hypothetical" ? pair.contained.high_s : null;
}

/** A bar on the shared time scale; the number beside it carries the value, so it is hidden from readers. */
function track(doc: Document, seconds: number | null, scale: number, className = ""): HTMLElement {
  const node = el(doc, "span", undefined, "track");
  node.setAttribute("aria-hidden", "true");
  if (seconds !== null) {
    const bar = el(doc, "span", undefined, `bar ${className}`.trim());
    bar.style.width = `${(seconds / scale) * 100}%`;
    node.append(bar);
  }
  return node;
}

function serviceSection(
  doc: Document,
  data: SiteData,
  service: SiteData["business_services"][number],
  scale: number,
): HTMLElement {
  const section = el(doc, "section", undefined, "service");
  section.dataset.service = service.id;
  const head = el(doc, "div", undefined, "service-head");
  head.append(el(doc, "h2", service.name));

  const times = el(doc, "dl", undefined, "times");
  const disruption = service.disruption;
  const dd1 = el(doc, "dd", disruption ? disruption.text : "Not measured", "disruption");
  const dd2 = el(doc, "dd", service.impact_tolerance.text, "impact-tolerance");
  times.append(el(doc, "dt", "Latest Disruption Duration"), dd1, el(doc, "dt", "Impact Tolerance"), dd2);
  times.append(el(doc, "dd", `(${service.impact_tolerance.label})`, "tolerance-label"));
  head.append(times);
  section.append(head);

  if (service.dependencies.length === 0) {
    section.append(el(doc, "p", "No Critical Dependencies", "empty"));
    return section;
  }
  const tolerance = service.impact_tolerance.seconds;
  const list = el(doc, "ul", undefined, "dependencies");
  list.style.setProperty("--tolerance", `${tolerance / scale}`);
  for (const dep of service.dependencies) {
    const past = dep.recovery !== null && dep.recovery.seconds > tolerance;
    const item = el(doc, "li", undefined, `dependency status-${dep.status.toLowerCase()}${past ? " past" : ""}`);
    const mark = el(doc, "span", STATUS_MARKS[dep.status], "mark");
    mark.setAttribute("aria-hidden", "true");
    const record = el(doc, "span", undefined, "record-id");
    if (dep.evidence) record.append(recordLink(doc, dep.evidence.record_id));
    item.append(
      el(doc, "span", dep.component, "component"),
      mark,
      el(doc, "span", dep.status, "status"),
      track(doc, dep.recovery?.seconds ?? null, scale, dep.recovery?.lower_bound ? "open" : ""),
      el(doc, "span", dep.recovery ? dep.recovery.text : "no recovery", "recovery"),
      el(doc, "span", dep.evidence ? day(dep.evidence.recorded_at) : "", "date"),
      record,
    );
    list.append(item);

    const without = hypothetical(data, service.id, dep.component);
    if (without !== null) {
      const row = el(doc, "li", undefined, "what-if");
      row.append(
        el(doc, "span", "with a fallback (hypothetical)", "component"),
        track(doc, without, scale, "hypothetical-bar"),
        el(doc, "span", `${oneDecimal(without)} s`, "recovery"),
        el(doc, "span", "no Experiment has measured it", "date"),
      );
      list.append(row);
    }
  }
  // Names the vertical rule where it stands; the header's list already states it to readers.
  const axis = el(doc, "div", undefined, "axis");
  axis.setAttribute("aria-hidden", "true");
  axis.style.setProperty("--tolerance", `${tolerance / scale}`);
  const rail = el(doc, "span", undefined, "axis-track");
  const label = el(doc, "span", "Impact Tolerance ", "axis-label");
  label.append(el(doc, "span", service.impact_tolerance.text, "axis-figure"));
  rail.append(label);
  axis.append(rail);
  section.append(axis, list);
  return section;
}

/** Whole units; the export's currency, `$` for USD. */
function whole(value: number, currency: string): string {
  const figure = Math.round(value).toLocaleString("en-US");
  return currency === "USD" ? `$${figure}` : `${currency} ${figure}`;
}

/** What the fallback saves per change, with everything it rests on. */
function worth(doc: Document, fallback: FallbackView): HTMLElement {
  const { difference, currency, without_fallback: without, with_fallback: withIt } = fallback;
  const component = withIt.pairs[0]?.component ?? "the";
  const frame = el(doc, "section", undefined, "worth");
  frame.append(
    el(doc, "h2", `What a ${component} fallback is worth`),
    el(doc, "p", `${whole(difference.low, currency)}–${whole(difference.high, currency)}`, "worth-figure"),
  );
  const tiers =
    without.tier === withIt.tier
      ? ""
      : ` and on the change dropping from ${TIER_NAMES[without.tier]} to ${TIER_NAMES[withIt.tier]} Change Risk Tier`;
  frame.append(
    el(
      doc,
      "p",
      `less expected Cost at Risk on one change. This rests on ${difference.label} inputs, on a hypothetical ` +
        `recovery${tiers}. Scored as of ${day(fallback.as_of)}.`,
      "worth-terms",
    ),
  );
  return frame;
}

export const SLO_MARKS = { Exhausted: "✕", Low: "◷" } as const;
/** Presentation only: a budget above 0 and at most this fraction is "low". */
export const SLO_LOW_BUDGET = 0.25;
export const NO_SLOS = "No Pipeline SLOs in the export";

function percent(fraction: number): string {
  return `${Math.round(fraction * 1000) / 10}%`;
}

function sloTile(doc: Document, slo: SloView): HTMLElement {
  const tile = el(doc, "div", undefined, "slo");
  tile.setAttribute("data-testid", `slo-${slo.id}`);
  tile.dataset.seeded = String(slo.seeded);

  const head = el(doc, "div", undefined, "slo-head");
  head.append(el(doc, "h3", slo.name));
  if (slo.seeded) head.append(el(doc, "span", "Seeded", "slo-seeded"));
  tile.append(head);

  const figures = el(doc, "dl", undefined, "slo-figures");
  figures.append(
    el(doc, "dt", "Target"),
    el(doc, "dd", percent(slo.target), "slo-target"),
    el(doc, "dt", "Attainment"),
    el(doc, "dd", slo.attainment === null ? "No data" : percent(slo.attainment), "slo-attainment"),
    el(doc, "dt", "Remaining budget"),
    el(doc, "dd", percent(slo.remaining_budget), "slo-budget"),
  );
  tile.append(figures);

  const bar = el(doc, "div", undefined, "slo-bar");
  const fill = el(doc, "div", undefined, "slo-fill");
  fill.style.width = percent(slo.remaining_budget);
  bar.append(fill);
  tile.append(bar);

  const state =
    slo.remaining_budget === 0 ? "Exhausted" : slo.remaining_budget <= SLO_LOW_BUDGET ? "Low" : null;
  if (state) {
    tile.classList.add(`slo-${state.toLowerCase()}`);
    const flag = el(doc, "p", undefined, "slo-flag");
    const mark = el(doc, "span", SLO_MARKS[state], "mark");
    mark.setAttribute("aria-hidden", "true");
    flag.append(mark, el(doc, "span", state, "status"));
    tile.append(flag);
  }
  return tile;
}

function sloPanel(doc: Document, data: SiteData): HTMLElement {
  const panel = el(doc, "section", undefined, "slo-panel");
  panel.append(el(doc, "h2", "Pipeline SLOs"));
  if (data.slos.length === 0) {
    panel.append(el(doc, "p", NO_SLOS, "empty"));
    return panel;
  }
  const grid = el(doc, "div", undefined, "slo-grid");
  for (const slo of data.slos) grid.append(sloTile(doc, slo));
  panel.append(grid);
  return panel;
}

const FRAMEWORK_NAMES: Record<string, string> = { dora: "DORA", "pra-fca": "UK\u00a0PRA/FCA", "nist-csf-2.0": "NIST CSF 2.0" };

/** The other three views, each named by what is in it, so none hides behind its menu word. */
function entrances(doc: Document, data: SiteData, navigate: Navigate): HTMLElement {
  const frameworks = [...new Set(data.controls.map((c) => c.framework))].map((id) => FRAMEWORK_NAMES[id] ?? id);
  const evidenced = data.controls.filter((c) => c.status === "Evidenced").length;
  const hidden = data.edges.filter((e) => e.hidden_coupling).length;
  const doors: [string, View, string, string][] = [
    [
      "Controls",
      "controls",
      frameworks.join(" · ") || "Regulatory frameworks",
      data.controls.length ? `${evidenced} of ${data.controls.length} mapped controls have evidence` : NO_CONTROLS,
    ],
    ["Changes", "forecasts", "What each change puts at risk", "Cost at Risk and minutes past tolerance, per change"],
    [
      "Graph",
      "graph",
      "What depends on what",
      hidden === 0
        ? "Components and the calls between them"
        : `Includes ${hidden === 1 ? "the coupling" : `${hidden} couplings`} Terraform didn't show`,
    ],
  ];
  const nav = el(doc, "nav", undefined, "entrances");
  nav.setAttribute("aria-label", "Explore");
  for (const [name, view, lead, line] of doors) {
    const door = el(doc, "button", undefined, "entrance");
    door.type = "button";
    door.append(
      el(doc, "span", name, "entrance-name"),
      el(doc, "span", lead, "entrance-lead"),
      el(doc, "span", line, "entrance-line"),
    );
    door.addEventListener("click", () => {
      navigate(view);
      doc.defaultView?.scrollTo?.(0, 0);
    });
    nav.append(door);
  }
  return nav;
}

function overviewContent(doc: Document, data: SiteData, navigate: Navigate): HTMLElement[] {
  const opening = el(doc, "div", undefined, "opening");
  opening.append(el(doc, "h1", headline(data)), el(doc, "p", LEDE, "lede"), el(doc, "p", DEMO_NOTE, "demo-note"));

  // One time scale for every service, with room past the longest figure.
  const seconds = data.business_services.flatMap((s) => [
    s.impact_tolerance.seconds,
    ...s.dependencies.map((d) => d.recovery?.seconds ?? 0),
  ]);
  const scale = Math.max(1, ...seconds) * 1.08;
  const services = data.business_services.map((s) => serviceSection(doc, data, s, scale));

  const fix = [...(data.fallback ? [worth(doc, data.fallback)] : []), decisions(doc)];

  const third = el(doc, "section", undefined, "third-party");
  third.append(
    el(doc, "h2", "Third-Party"),
    riskList(doc, data.third_party_components, "No Third-Party Components"),
  );

  return [opening, entrances(doc, data, navigate), ...services.slice(0, 1), ...fix, ...services.slice(1), figuresStrip(doc, data), third, sloPanel(doc, data)];
}

function controlItem(doc: Document, control: ControlView): HTMLElement {
  const item = el(doc, "li", undefined, `control control-${control.status.toLowerCase().replace(" ", "-")}`);
  item.dataset.status = control.status;
  const mark = el(doc, "span", CONTROL_MARKS[control.status], "mark");
  mark.setAttribute("aria-hidden", "true");
  const records = el(doc, "span", undefined, "control-records");
  const count = control.record_ids.length;
  if (count > 0) {
    const all = el(doc, "details");
    all.append(el(doc, "summary", count === 1 ? "1 record" : `${count} records`));
    for (const id of control.record_ids) all.append(recordLink(doc, id), " ");
    records.append(all);
  }
  item.append(
    el(doc, "span", control.id, "control-id"),
    mark,
    el(doc, "span", control.status, "status"),
    el(doc, "span", control.latest_recorded_at ? day(control.latest_recorded_at) : "No record", "date"),
    records,
  );
  return item;
}

/** Controls grouped by framework in export order; `filter` keeps only one Control Status. */
function controlGroups(doc: Document, controls: ControlView[], filter: ControlStatus | null): HTMLElement {
  const wrap = el(doc, "div", undefined, "control-groups");
  const shown = controls.filter((c) => filter === null || c.status === filter);
  if (shown.length === 0) {
    wrap.append(el(doc, "p", filter ? `No Controls are ${filter}` : NO_CONTROLS, "empty"));
    return wrap;
  }
  const frameworks = [...new Set(shown.map((c) => c.framework))];
  for (const framework of frameworks) {
    const group = el(doc, "section", undefined, "control-group");
    group.dataset.framework = framework;
    group.append(el(doc, "h2", framework));
    const list = el(doc, "ul", undefined, "controls");
    for (const control of shown.filter((c) => c.framework === framework)) list.append(controlItem(doc, control));
    group.append(list);
    wrap.append(group);
  }
  return wrap;
}

function controlsContent(doc: Document, data: SiteData): HTMLElement[] {
  const h1 = el(doc, "h1", "Control status");
  if (data.controls.length === 0) return [h1, el(doc, "p", NO_CONTROLS, "empty")];
  const filters = el(doc, "div", undefined, "control-filters");
  filters.setAttribute("role", "group");
  filters.setAttribute("aria-label", "Filter by Control Status");
  const groups = el(doc, "div");
  let active: ControlStatus | null = null;
  const buttons = new Map<ControlStatus | null, HTMLButtonElement>();
  const show = (next: ControlStatus | null): void => {
    active = next;
    for (const [status, button] of buttons) button.setAttribute("aria-pressed", String(status === active));
    groups.replaceChildren(controlGroups(doc, data.controls, active));
  };
  for (const status of [null, ...CONTROL_STATUSES]) {
    const button = el(doc, "button", status ?? "All");
    button.type = "button";
    button.addEventListener("click", () => show(status));
    buttons.set(status, button);
    filters.append(button);
  }
  show(null);
  return [h1, filters, groups];
}

export const STAND_IN =
  "Stand-in evidence: this is a demo estate, so Experiments stand in for incidents. No measurement here comes from a real incident.";
export const NO_FORECASTS = "No Change Forecast Records in the export";
export const NO_DURATIONS = "No durations recorded";
export const NO_COST = "No cost recorded";
export const UNMATCHED = "Unmatched";
export const NO_TOLERANCE = "No Impact Tolerance";
export const NO_FALLBACK = "No with- and without-fallback comparison in the export";
export const HYPOTHETICAL =
  "Hypothetical: no Experiment has measured a redis fallback. The with-fallback figures rest on a hand-written record that is not in the Evidence Ledger.";

const SCENARIO_NAMES = { contained: "Contained", likely: "Likely", bad: "Bad" } as const;
type Scenario = keyof typeof SCENARIO_NAMES;
const SCENARIOS = Object.keys(SCENARIO_NAMES) as Scenario[];
const TIER_NAMES: Record<ForecastView["tier"], string> = { low: "Low", medium: "Medium", high: "High" };

// The formats below mirror the PR comment's (its `_minutes` and `_money`), so the two read alike.

/** One decimal without `.0`; an exact tie rounds to even, as the PR comment's does. */
function oneDecimal(value: number): string {
  return (value % 1 === 0.25 ? value - 0.05 : value).toFixed(1).replace(/\.0$/, "");
}

/** `low–high`, or one figure when both ends print alike. */
function span(low: string, high: string): string {
  return low === high ? low : `${low}\u2013${high}`;
}

/** Seconds as minutes; a breach too small to print is `<0.1`, never `0`. */
function minutes(seconds: number): string {
  if (seconds === 0) return "0";
  const value = seconds / 60;
  return value < 0.1 ? "<0.1" : oneDecimal(value);
}

function predicted(duration: {
  low_s: number;
  high_s: number;
  source: { label: string; note?: string | null };
}): string {
  const { label, note } = duration.source;
  const figure = span(oneDecimal(duration.low_s), oneDecimal(duration.high_s));
  return `${figure} s (${note ? `${label}; ${note}` : label})`;
}

/** Both ends of the range, even when equal, then its label. */
function money(value: Pick<Money, "low" | "high" | "label">, currency: string): string {
  const format = (n: number) => n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${currency} ${format(value.low)}\u2013${format(value.high)} (${value.label})`;
}

/** A table that scrolls inside its own focusable, labelled wrapper, so a narrow page does not. */
function table(doc: Document, label: string, headings: string[], rows: HTMLTableRowElement[]): HTMLElement {
  const wrap = el(doc, "div", undefined, "table-scroll");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", label);
  wrap.tabIndex = 0;
  const node = el(doc, "table");
  const head = el(doc, "tr");
  for (const heading of headings) {
    const cell = el(doc, "th", heading);
    cell.scope = "col";
    head.append(cell);
  }
  const thead = el(doc, "thead");
  thead.append(head);
  const tbody = el(doc, "tbody");
  tbody.append(...rows);
  // Narrow screens stack each row, so every cell carries its column's name.
  for (const row of rows) {
    [...row.cells].forEach((cell, i) => (cell.dataset.label = headings[i]));
  }
  node.append(thead, tbody);
  wrap.append(node);
  return wrap;
}

function rowHeader(doc: Document, text: string): HTMLTableCellElement {
  const cell = el(doc, "th", text);
  cell.scope = "row";
  return cell;
}

const PREDICTED_HEADINGS = SCENARIOS.map((s) => `Predicted ${s}`);

function scenarioCells(doc: Document, pair: ForecastPairView | FallbackPairView): HTMLTableCellElement[] {
  return SCENARIOS.map((scenario) => el(doc, "td", predicted(pair[scenario]), scenario));
}

function measuredCell(doc: Document, measured: MeasuredView[]): HTMLTableCellElement {
  const cell = el(doc, "td", undefined, "measured");
  if (measured.length === 0) {
    cell.append(el(doc, "span", UNMATCHED, "unmatched"));
    return cell;
  }
  const list = el(doc, "ul");
  for (const m of measured) {
    const item = el(doc, "li");
    item.append(
      el(doc, "span", `${m.lower_bound ? "at least " : ""}${oneDecimal(m.seconds)} s`, "seconds"),
      " ",
      el(doc, "span", day(m.started_at), "date"),
      " ",
      recordLink(doc, m.record_id),
    );
    list.append(item);
  }
  cell.append(list);
  return cell;
}

function pairTable(doc: Document, pr: number, pairs: ForecastPairView[]): HTMLElement {
  if (pairs.length === 0) return el(doc, "p", NO_DURATIONS, "empty");
  const rows = pairs.map((pair) => {
    const row = el(doc, "tr");
    row.append(
      rowHeader(doc, pair.business_service),
      el(doc, "td", pair.component),
      ...scenarioCells(doc, pair),
      measuredCell(doc, pair.measured),
    );
    return row;
  });
  const headings = ["Business Service", "Component", ...PREDICTED_HEADINGS, "Measured"];
  return table(doc, `PR #${pr} durations`, headings, rows);
}

/** One line per scenario the service has a figure for: its minutes beyond Impact Tolerance. */
function breachLines(service: ServiceBreach, scenarios: Scenario[], prefix = ""): string[] {
  return scenarios.flatMap((scenario) => {
    const beyond = service[scenario];
    if (beyond === null) return [];
    const figure = span(minutes(beyond.low_s), minutes(beyond.high_s));
    return [`${prefix}${SCENARIO_NAMES[scenario]} ${figure} min`];
  });
}

function breachCell(doc: Document, lines: string[]): HTMLTableCellElement {
  const cell = el(doc, "td", undefined, "breach");
  if (lines.length === 0) cell.textContent = NO_TOLERANCE;
  else cell.append(...lines.map((line) => el(doc, "div", line)));
  return cell;
}

function unpricedNotes(doc: Document, services: string[]): HTMLElement[] {
  return services.map((service) =>
    el(
      doc,
      "p",
      `${service} has no pricing entry, so no lost payments, support load or SLA credits are priced for it.`,
      "unpriced",
    ),
  );
}

/** Money and the minutes beyond Impact Tolerance, in the same row. */
function costBlock(doc: Document, pr: number, cost: ForecastCostView): HTMLElement[] {
  // The export carries no scenario weights, so the expected cost shows all three breaches.
  const figures: [string, Money, Scenario[]][] = [
    ["Expected cost", cost.expected, SCENARIOS],
    ["Worst case (bad, not weighted)", cost.worst_case, ["bad"]],
  ];
  const rows = figures.map(([name, value, scenarios]) => {
    const row = el(doc, "tr");
    row.append(rowHeader(doc, name), el(doc, "td", money(value, cost.currency), "money"));
    for (const service of cost.services) row.append(breachCell(doc, breachLines(service, scenarios)));
    return row;
  });
  const headings = ["Figure", "Cost", ...cost.services.map((s) => `${s.business_service} beyond tolerance`)];
  return [table(doc, `PR #${pr} cost`, headings, rows), ...unpricedNotes(doc, cost.services_without_pricing)];
}

function forecastBlock(doc: Document, forecast: ForecastView): HTMLElement {
  const block = el(doc, "article", undefined, "forecast");
  block.append(
    el(doc, "h2", `PR #${forecast.pr}`),
    el(
      doc,
      "p",
      `Merge commit ${forecast.merge_commit} \u00b7 as of ${day(forecast.as_of)} \u00b7 ` +
        `Change Risk Tier ${TIER_NAMES[forecast.tier]}`,
      "forecast-meta",
    ),
    ...(forecast.cost ? costBlock(doc, forecast.pr, forecast.cost) : [el(doc, "p", NO_COST, "empty")]),
    pairTable(doc, forecast.pr, forecast.pairs),
  );
  return block;
}

/** Both sides' expected cost and tier, then the difference, each money figure beside its minutes beyond tolerance. */
function fallbackCost(doc: Document, fallback: FallbackView): HTMLElement {
  const { without_fallback: without, with_fallback: withIt, currency } = fallback;
  const services = without.services.map((s) => s.business_service);
  const breachesOf = (side: FallbackSideView, id: string, prefix?: string) => {
    const service = side.services.find((s) => s.business_service === id);
    return service ? breachLines(service, SCENARIOS, prefix) : [];
  };
  const row = (name: string, tier: string, cost: string, lines: (service: string) => string[]) => {
    const node = el(doc, "tr");
    node.append(rowHeader(doc, name), el(doc, "td", tier, "tier"), el(doc, "td", cost, "money"));
    for (const service of services) node.append(breachCell(doc, lines(service)));
    return node;
  };
  const side = (name: string, value: FallbackSideView) =>
    row(name, TIER_NAMES[value.tier], money(value.expected, currency), (id) => breachesOf(value, id));
  const rows = [
    side("Without fallback", without),
    side("With hypothetical fallback", withIt),
    row("Difference (without \u2212 with)", "", money(fallback.difference, currency), (id) => [
      ...breachesOf(without, id, "Without: "),
      ...breachesOf(withIt, id, "With: "),
    ]),
  ];
  const headings = [
    "Case",
    "Change Risk Tier",
    "Expected cost",
    ...services.map((s) => `${s} beyond tolerance`),
  ];
  return table(doc, "Redis fallback cost", headings, rows);
}

/** Each side's predicted durations; only a ledger record is linked. */
function fallbackDurations(doc: Document, fallback: FallbackView): HTMLElement {
  const sides: [string, FallbackSideView][] = [
    ["Without fallback", fallback.without_fallback],
    ["With hypothetical fallback", fallback.with_fallback],
  ];
  const rows = sides.flatMap(([name, side]) =>
    side.pairs.map((pair) => {
      const row = el(doc, "tr");
      row.append(
        rowHeader(doc, name),
        el(doc, "td", pair.business_service),
        el(doc, "td", pair.component),
        ...scenarioCells(doc, pair),
      );
      const id = pair.contained.source.record_id;
      const source = el(doc, "td", undefined, "source");
      if (id === fallback.what_if_record_id) source.textContent = `${id} (not in the Evidence Ledger)`;
      else if (id) source.append(recordLink(doc, id));
      row.append(source);
      return row;
    }),
  );
  const headings = [
    "Case",
    "Business Service",
    "Component",
    ...PREDICTED_HEADINGS,
    "Contained source",
  ];
  return table(doc, "Redis fallback durations", headings, rows);
}

function fallbackBlock(doc: Document, fallback: FallbackView | null): HTMLElement {
  if (!fallback) return el(doc, "p", NO_FALLBACK, "no-fallback");
  const block = el(doc, "article", undefined, "fallback");
  const unpriced = new Set([
    ...fallback.without_fallback.services_without_pricing,
    ...fallback.with_fallback.services_without_pricing,
  ]);
  block.append(
    el(doc, "h2", "What a redis fallback would save"),
    el(doc, "p", HYPOTHETICAL, "hypothetical"),
    el(doc, "p", `As of ${day(fallback.as_of)}`, "forecast-meta"),
    fallbackCost(doc, fallback),
    ...unpricedNotes(doc, [...unpriced]),
    fallbackDurations(doc, fallback),
  );
  return block;
}

function forecastsContent(doc: Document, data: SiteData): HTMLElement[] {
  const panel = el(doc, "section", undefined, "forecasts");
  panel.setAttribute("aria-label", "Changes");
  panel.append(el(doc, "p", STAND_IN, "stand-in"), fallbackBlock(doc, data.fallback));
  if (data.forecasts.length === 0) panel.append(el(doc, "p", NO_FORECASTS, "empty"));
  else panel.append(...data.forecasts.map((forecast) => forecastBlock(doc, forecast)));
  return [el(doc, "h1", "What each change puts at risk"), panel];
}

function fillDetail(doc: Document, panel: Element, data: SiteData, id: string | null): void {
  const detail = id ? componentDetail(data, id) : null;
  if (!detail) {
    panel.replaceChildren(
      el(doc, "h2", "Detail"),
      el(doc, "p", "Select a Component to see its detail.", "empty"),
    );
    return;
  }
  const heading = el(doc, "h2", detail.id);
  const kind = detail.thirdParty ? "Third-Party Component" : "Component";
  const list = el(doc, "ul", undefined, "services");
  for (const s of detail.services) {
    const item = el(doc, "li", undefined, "service-status");
    item.append(el(doc, "span", s.name, "service-name"));
    if (s.status === null) {
      item.append(el(doc, "span", "not a Critical Dependency", "status none"));
    } else {
      const mark = el(doc, "span", STATUS_MARKS[s.status], "mark");
      mark.setAttribute("aria-hidden", "true");
      item.classList.add(`status-${s.status.toLowerCase()}`);
      item.append(mark, el(doc, "span", s.status, "status"));
      if (s.recordId) {
        item.append(recordLink(doc, s.recordId));
      }
    }
    list.append(item);
  }
  panel.replaceChildren(
    heading,
    el(doc, "p", kind, "kind"),
    el(doc, "p", `Blast Radius ${detail.blastRadius}`, "blast-radius"),
    list,
  );
}

/** The graph view; the detail panel fills when a Component is selected. */
function graphContent(
  doc: Document,
  data: SiteData,
  options: RenderOptions,
  graphs: { current: MountedGraph | null },
): { content: HTMLElement[]; start: (frame: ParentNode) => void } {
  const h1 = el(doc, "h1", "Dependency graph");
  if (data.components.length === 0) {
    return { content: [h1, el(doc, "p", NO_COMPONENTS, "empty")], start: () => {} };
  }
  const canvas = el(doc, "div", undefined, "graph-canvas");
  canvas.setAttribute("role", "img");
  canvas.setAttribute(
    "aria-label",
    "Dependency graph. Square size is Blast Radius; red ring Failing; double ring Third-Party; dashed edge hidden coupling.",
  );
  // Keyboard route to the same selection the canvas offers.
  const picker = el(doc, "ul", undefined, "component-picker");
  for (const c of data.components) {
    const item = el(doc, "li");
    const button = el(doc, "button", c.id);
    button.type = "button";
    button.addEventListener("click", () => {
      const pressed = button.getAttribute("aria-pressed") === "true";
      for (const other of picker.querySelectorAll("button")) other.setAttribute("aria-pressed", "false");
      if (pressed) graphs.current?.clear();
      else {
        button.setAttribute("aria-pressed", "true");
        graphs.current?.select(c.id);
      }
    });
    item.append(button);
    picker.append(item);
  }
  const legend = el(
    doc,
    "p",
    "Square size: Blast Radius. Red solid ring: Failing. Double ring: Third-Party. Dashed edge: hidden coupling.",
    "legend",
  );
  return {
    content: [h1, canvas, legend, picker],
    start: (frame) => {
      const panel = frame.querySelector(".detail");
      graphs.current = mountGraph(
        canvas,
        data,
        (id) => {
          if (panel) fillDetail(doc, panel, data, id);
        },
        { headless: options.headless },
      );
    },
  };
}

/** Prints the export's own strings; only the drawing's scale, the counts in the headline and entrances, and rounded money are worked out here. */
export function render(root: HTMLElement, data: SiteData, options: RenderOptions = {}): void {
  const doc = root.ownerDocument;
  const view = options.view ?? "overview";
  const graphs: { current: MountedGraph | null } = { current: null };
  const navigate: Navigate = (next) => {
    graphs.current?.destroy();
    render(root, data, { ...options, view: next });
  };
  if (view === "graph") {
    const { content, start } = graphContent(doc, data, options, graphs);
    mount(root, data, content, view, navigate);
    start(root);
  } else if (view === "controls") {
    mount(root, data, controlsContent(doc, data), view, navigate);
  } else if (view === "forecasts") {
    mount(root, data, forecastsContent(doc, data), view, navigate);
  } else {
    mount(root, data, overviewContent(doc, data, navigate), view, navigate);
  }
}

export function renderLoading(root: HTMLElement, file: string): void {
  const doc = root.ownerDocument;
  mount(root, null, [el(doc, "h1", "Recoverable"), el(doc, "p", `Loading ${file}`, "loading")]);
}

export function renderError(root: HTMLElement, file: string, reason: string): void {
  const doc = root.ownerDocument;
  const message = el(doc, "p", `Could not load ${file}: ${reason}`, "error");
  message.setAttribute("role", "alert");
  mount(root, null, [el(doc, "h1", "Recoverable"), message]);
}
