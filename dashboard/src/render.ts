import type { DependencyView, SiteData } from "./generated/site-data";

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

/** Prints the export's own strings; nothing is computed here. */
export function render(root: HTMLElement, data: SiteData): void {
  const doc = root.ownerDocument;
  const nodes: HTMLElement[] = [];

  const coverage = el(doc, "section", undefined, "coverage");
  coverage.setAttribute("aria-label", "Coverage");
  coverage.append(el(doc, "h2", "Coverage"), el(doc, "p", data.coverage.text, "coverage-text"));
  nodes.push(coverage);

  for (const service of data.business_services) {
    const section = el(doc, "section", undefined, "service");
    section.dataset.service = service.id;
    section.append(el(doc, "h2", service.name));
    if (service.dependencies.length === 0) {
      section.append(el(doc, "p", "No Critical Dependencies", "empty"));
    } else {
      const list = el(doc, "ul", undefined, "dependencies");
      for (const dep of service.dependencies) {
        const item = el(doc, "li", undefined, `dependency status-${dep.status.toLowerCase()}`);
        const mark = el(doc, "span", STATUS_MARKS[dep.status], "mark");
        mark.setAttribute("aria-hidden", "true");
        item.append(
          el(doc, "span", dep.component, "component"),
          mark,
          el(doc, "span", dep.status, "status"),
        );
        list.append(item);
      }
      section.append(list);
    }
    nodes.push(section);
  }

  root.replaceChildren(el(doc, "h1", "Recoverable"), ...nodes);
}

export function renderError(root: HTMLElement, file: string, reason: string): void {
  const doc = root.ownerDocument;
  const message = el(doc, "p", `Could not load ${file}: ${reason}`, "error");
  message.setAttribute("role", "alert");
  root.replaceChildren(el(doc, "h1", "Recoverable"), message);
}
