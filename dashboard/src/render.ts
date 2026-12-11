import type { ComponentRisk, ControlView, DependencyView, SiteData } from "./generated/site-data";
import { componentDetail, LEDGER_URL, mountGraph, NO_COMPONENTS, type MountedGraph } from "./graph";

export type View = "overview" | "graph" | "controls";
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

/** The rail lists the views of the design brief. */
function rail(doc: Document, current: View, navigate?: Navigate): HTMLElement {
  const nav = el(doc, "nav", undefined, "rail");
  nav.setAttribute("aria-label", "Views");
  nav.append(el(doc, "p", "Recoverable", "brand"));
  const list = el(doc, "ul");
  const views: [string, View][] = [
    ["Overview", "overview"],
    ["Dependency graph", "graph"],
    ["Control status", "controls"],
  ];
  for (const [name, view] of views) {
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

function shell(
  doc: Document,
  strip: HTMLElement | null,
  content: HTMLElement[],
  current: View,
  navigate?: Navigate,
): HTMLElement[] {
  const main = el(doc, "main", undefined, "content");
  main.append(...content);
  const detail = el(doc, "aside", undefined, "detail");
  detail.setAttribute("aria-label", "Detail");
  detail.append(el(doc, "h2", "Detail"), el(doc, "p", "Select a view element to see its detail.", "empty"));
  const body = el(doc, "div", undefined, "body");
  const pane = el(doc, "div", undefined, "pane");
  pane.append(...(strip ? [strip] : []), main);
  body.append(pane, detail);
  return [rail(doc, current, navigate), body];
}

function mount(
  root: HTMLElement,
  strip: HTMLElement | null,
  content: HTMLElement[],
  current: View = "overview",
  navigate?: Navigate,
): void {
  const doc = root.ownerDocument;
  const frame = el(doc, "div", undefined, "shell");
  frame.append(...shell(doc, strip, content, current, navigate));
  root.replaceChildren(frame);
}

/** A date is the exported timestamp cut to its YYYY-MM-DD prefix. */
function day(recordedAt: string): string {
  return recordedAt.slice(0, 10);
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
  coverage.append(el(doc, "p", data.coverage.text, "coverage-text"), el(doc, "h2", "Coverage"));
  const risks = figure(doc, "Concentration Risks", "risks-figure");
  risks.append(
    el(doc, "h2", "Concentration Risks"),
    riskList(doc, data.concentration_risks, "No Concentration Risks"),
  );
  strip.append(coverage, risks);
  return strip;
}

function serviceSection(doc: Document, service: SiteData["business_services"][number]): HTMLElement {
  const section = el(doc, "section", undefined, "service");
  section.dataset.service = service.id;
  section.append(el(doc, "h2", service.name));

  const times = el(doc, "dl", undefined, "times");
  const disruption = service.disruption;
  const dd1 = el(doc, "dd", disruption ? disruption.text : "Not measured", "disruption");
  const dd2 = el(doc, "dd", service.impact_tolerance.text, "impact-tolerance");
  times.append(el(doc, "dt", "Disruption Duration"), dd1, el(doc, "dt", "Impact Tolerance"), dd2);
  section.append(times);

  if (service.dependencies.length === 0) {
    section.append(el(doc, "p", "No Critical Dependencies", "empty"));
    return section;
  }
  const list = el(doc, "ul", undefined, "dependencies");
  for (const dep of service.dependencies) {
    const item = el(doc, "li", undefined, `dependency status-${dep.status.toLowerCase()}`);
    const mark = el(doc, "span", STATUS_MARKS[dep.status], "mark");
    mark.setAttribute("aria-hidden", "true");
    item.append(
      el(doc, "span", dep.component, "component"),
      mark,
      el(doc, "span", dep.status, "status"),
      el(doc, "span", dep.evidence ? day(dep.evidence.recorded_at) : "", "date"),
      el(doc, "span", dep.evidence ? dep.evidence.record_id : "", "record-id"),
    );
    list.append(item);
  }
  section.append(list);
  return section;
}

function overviewContent(doc: Document, data: SiteData): HTMLElement[] {
  const content: HTMLElement[] = [el(doc, "h1", "Overview")];
  for (const service of data.business_services) content.push(serviceSection(doc, service));

  const third = el(doc, "section", undefined, "third-party");
  third.append(
    el(doc, "h2", "Third-Party"),
    riskList(doc, data.third_party_components, "No Third-Party Components"),
  );
  content.push(third);
  return content;
}

function controlItem(doc: Document, control: ControlView): HTMLElement {
  const item = el(doc, "li", undefined, `control control-${control.status.toLowerCase().replace(" ", "-")}`);
  item.dataset.status = control.status;
  const mark = el(doc, "span", CONTROL_MARKS[control.status], "mark");
  mark.setAttribute("aria-hidden", "true");
  const records = el(doc, "span", undefined, "control-records");
  for (const id of control.record_ids) {
    const link = el(doc, "a", id, "record-link");
    link.href = LEDGER_URL;
    link.target = "_blank";
    link.rel = "noopener";
    records.append(link, " ");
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
        const link = el(doc, "a", s.recordId, "record-link");
        link.href = LEDGER_URL;
        link.target = "_blank";
        link.rel = "noopener";
        item.append(link);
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
    "Dependency graph. Dot size is Blast Radius; red ring Failing; amber double ring Third-Party; dashed edge hidden coupling.",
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
    "Dot size: Blast Radius. Red solid ring: Failing. Amber double ring: Third-Party. Dashed edge: hidden coupling.",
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

/** Prints the export's own strings; nothing is computed here. */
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
    mount(root, figuresStrip(doc, data), content, view, navigate);
    start(root);
  } else if (view === "controls") {
    mount(root, figuresStrip(doc, data), controlsContent(doc, data), view, navigate);
  } else {
    mount(root, figuresStrip(doc, data), overviewContent(doc, data), view, navigate);
  }
}

export function renderLoading(root: HTMLElement, file: string): void {
  const doc = root.ownerDocument;
  mount(root, null, [el(doc, "h1", "Overview"), el(doc, "p", `Loading ${file}`, "loading")]);
}

export function renderError(root: HTMLElement, file: string, reason: string): void {
  const doc = root.ownerDocument;
  const message = el(doc, "p", `Could not load ${file}: ${reason}`, "error");
  message.setAttribute("role", "alert");
  mount(root, null, [el(doc, "h1", "Overview"), message]);
}
