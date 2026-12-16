import cytoscape from "cytoscape";
import type { ElementDefinition, StylesheetJson } from "cytoscape";
import type { DependencyView, SiteData } from "./generated/site-data";

/** Where a Component's Experiment Records live: records are not published as site files. */
export const LEDGER_URL = "https://github.com/Dillon-Based/recoverable/tree/main/evidence/ledger";

export const NO_COMPONENTS = "No Components in the export";

/** Node size in px for a Blast Radius count: `24 + 12 * count`, read from node data. */
const SIZE_MIN = 24;
const SIZE_PER_SERVICE = 12;

type Palette = { bg: string; fg: string; muted: string; line: string; failing: string; accent: string };

// Mirrors the light tokens in style.css; used when the stylesheet is not loaded (tests).
const FALLBACK: Palette = {
  bg: "#f3ecdc",
  fg: "#17140f",
  muted: "#4a3f2e",
  line: "#a8874c",
  failing: "#8c2a1f",
  accent: "#6e5022",
};

/** Reads the CSS tokens so the graph and the page share one palette. */
export function palette(doc: Document = document): Palette {
  const computed = doc.defaultView?.getComputedStyle(doc.documentElement);
  const out = { ...FALLBACK };
  if (!computed) return out;
  for (const key of Object.keys(out) as (keyof Palette)[]) {
    const value = computed.getPropertyValue(`--${key}`).trim();
    if (value) out[key] = value;
  }
  return out;
}

function failingComponents(data: SiteData): Set<string> {
  const failing = new Set<string>();
  for (const service of data.business_services) {
    for (const dep of service.dependencies) if (dep.status === "Failing") failing.add(dep.component);
  }
  return failing;
}

/** One node per exported Component and one edge per exported edge; nothing is derived. */
export function graphElements(data: SiteData): ElementDefinition[] {
  const failing = failingComponents(data);
  const nodes: ElementDefinition[] = data.components.map((c) => ({
    group: "nodes",
    data: { id: c.id, size: SIZE_MIN + SIZE_PER_SERVICE * c.blast_radius.length },
    classes: [failing.has(c.id) ? "failing" : "", c.third_party ? "third-party" : ""]
      .filter(Boolean)
      .join(" "),
  }));
  const edges: ElementDefinition[] = data.edges.map((e, i) => ({
    group: "edges",
    data: { id: `edge-${i}`, source: e.from, target: e.to },
    classes: e.hidden_coupling ? "hidden" : "",
  }));
  return [...nodes, ...edges];
}

/** Rings differ by width and style as well as colour; a Component both Failing and Third-Party shows both. */
export function graphStyle(colors: Palette = FALLBACK): StylesheetJson {
  return [
    {
      selector: "node",
      style: {
        width: "data(size)",
        height: "data(size)",
        "background-color": colors.fg,
        shape: "rectangle",
        "border-width": 1,
        "border-style": "solid",
        "border-color": colors.line,
        label: "data(id)",
        color: colors.fg,
        "font-family": "Josefin Sans, system-ui, sans-serif",
        "font-size": 12,
        "text-valign": "bottom",
        "text-margin-y": 6,
        "text-background-color": colors.bg,
        "text-background-opacity": 0.8,
        "text-background-padding": "2px",
      },
    },
    {
      selector: "node.third-party",
      style: { "border-width": 4, "border-style": "double", "border-color": colors.accent },
    },
    {
      selector: "node.failing",
      style: { "border-width": 4, "border-style": "solid", "border-color": colors.failing },
    },
    {
      selector: "node.failing.third-party",
      style: { "outline-width": 3, "outline-style": "solid", "outline-color": colors.accent, "outline-offset": 1 },
    },
    {
      selector: "node:selected",
      style: { "underlay-color": colors.accent, "underlay-opacity": 0.25, "underlay-padding": 6 },
    },
    {
      selector: "edge",
      style: {
        width: 1.5,
        "line-style": "solid",
        "line-color": colors.muted,
        "target-arrow-color": colors.muted,
        "target-arrow-shape": "triangle",
        "curve-style": "bezier",
      },
    },
    { selector: "edge.hidden", style: { "line-style": "dashed", "line-dash-pattern": [6, 4] } },
  ];
}

export interface ServiceStatus {
  service: string;
  name: string;
  /** null when the Component is in the Blast Radius but not a Critical Dependency of the service. */
  status: DependencyView["status"] | null;
  recordId: string | null;
}

export interface ComponentDetail {
  id: string;
  thirdParty: boolean;
  blastRadius: number;
  services: ServiceStatus[];
}

/** The detail of one Component, read from the export; null for an unknown id. */
export function componentDetail(data: SiteData, id: string): ComponentDetail | null {
  const component = data.components.find((c) => c.id === id);
  if (!component) return null;
  const services = component.blast_radius.map((serviceId): ServiceStatus => {
    const service = data.business_services.find((s) => s.id === serviceId);
    const dep = service?.dependencies.find((d) => d.component === id);
    return {
      service: serviceId,
      name: service?.name ?? serviceId,
      status: dep ? dep.status : null,
      recordId: dep?.evidence ? dep.evidence.record_id : null,
    };
  });
  return {
    id,
    thirdParty: component.third_party,
    blastRadius: component.blast_radius.length,
    services,
  };
}

export interface MountedGraph {
  select(id: string): void;
  clear(): void;
  destroy(): void;
}

/** Draws the graph once with Cytoscape's built-in layout and reports selection. */
export function mountGraph(
  container: HTMLElement,
  data: SiteData,
  onSelect: (id: string | null) => void,
  options: { headless?: boolean } = {},
): MountedGraph {
  const cy = cytoscape({
    container: options.headless ? undefined : container,
    headless: options.headless ?? false,
    styleEnabled: true,
    elements: graphElements(data),
    style: graphStyle(palette(container.ownerDocument)),
    layout: { name: "breadthfirst", directed: true, animate: false, padding: 24 },
    boxSelectionEnabled: false,
    autounselectify: false,
  });
  cy.on("select", "node", (event) => {
    cy.nodes().not(event.target).unselect();
    onSelect(event.target.id());
  });
  cy.on("unselect", "node", () => {
    if (cy.nodes(":selected").empty()) onSelect(null);
  });
  return {
    select: (id) => void cy.getElementById(id).select(),
    clear: () => void cy.elements().unselect(),
    destroy: () => cy.destroy(),
  };
}
