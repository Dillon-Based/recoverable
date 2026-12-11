import type { ComponentRisk, DependencyView, SiteData } from "./generated/site-data";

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

/** The rail lists the views of the design brief; only the overview exists yet. */
function rail(doc: Document): HTMLElement {
  const nav = el(doc, "nav", undefined, "rail");
  nav.setAttribute("aria-label", "Views");
  nav.append(el(doc, "p", "Recoverable", "brand"));
  const list = el(doc, "ul");
  const views: [string, boolean][] = [
    ["Overview", true],
    ["Dependency graph", false],
    ["Control status", false],
  ];
  for (const [name, active] of views) {
    const item = el(doc, "li", name, active ? "view active" : "view inactive");
    if (active) item.setAttribute("aria-current", "page");
    else item.setAttribute("aria-disabled", "true");
    list.append(item);
  }
  nav.append(list);
  return nav;
}

function shell(doc: Document, strip: HTMLElement | null, content: HTMLElement[]): HTMLElement[] {
  const main = el(doc, "main", undefined, "content");
  main.append(...content);
  const detail = el(doc, "aside", undefined, "detail");
  detail.setAttribute("aria-label", "Detail");
  detail.append(el(doc, "h2", "Detail"), el(doc, "p", "Select a view element to see its detail.", "empty"));
  const body = el(doc, "div", undefined, "body");
  const pane = el(doc, "div", undefined, "pane");
  pane.append(...(strip ? [strip] : []), main);
  body.append(pane, detail);
  return [rail(doc), body];
}

function mount(root: HTMLElement, strip: HTMLElement | null, content: HTMLElement[]): void {
  const doc = root.ownerDocument;
  const frame = el(doc, "div", undefined, "shell");
  frame.append(...shell(doc, strip, content));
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

/** Prints the export's own strings; nothing is computed here. */
export function render(root: HTMLElement, data: SiteData): void {
  const doc = root.ownerDocument;
  const content: HTMLElement[] = [el(doc, "h1", "Overview")];
  for (const service of data.business_services) content.push(serviceSection(doc, service));

  const third = el(doc, "section", undefined, "third-party");
  third.append(
    el(doc, "h2", "Third-Party"),
    riskList(doc, data.third_party_components, "No Third-Party Components"),
  );
  content.push(third);

  mount(root, figuresStrip(doc, data), content);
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
