import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import cytoscape from "cytoscape";
import { beforeEach, describe, expect, it } from "vitest";
import type { SiteData } from "../src/generated/site-data";
import { componentDetail, graphElements, graphStyle, mountGraph } from "../src/graph";
import { headline, render } from "../src/render";
import { button, currentView, detail, image, views } from "./support/dom";

// The ring colours of the palette.
const FAILING = "#8c2a1f";
const ACCENT = "#6e5022";

function fixture(name: string): SiteData {
  return JSON.parse(readFileSync(resolve(process.cwd(), "test/fixtures", `${name}.json`), "utf8"));
}

function model(data: SiteData) {
  return cytoscape({ headless: true, styleEnabled: true, elements: graphElements(data), style: graphStyle() });
}

describe("graph model", () => {
  const data = fixture("graph");

  it("[8.5:AC-1] has one node per Component and one edge per exported edge", () => {
    const cy = model(data);
    expect(cy.nodes().map((n) => n.id()).sort()).toEqual(data.components.map((c) => c.id).sort());
    expect(cy.edges()).toHaveLength(data.edges.length);
  });

  it("[8.5:AC-1] marks redis Failing with the solid red ring", () => {
    const redis = model(data).getElementById("redis");
    expect(redis.hasClass("failing")).toBe(true);
    expect(redis.style("border-width")).toBe("4px");
    expect(redis.style("border-style")).toBe("solid");
    expect(model(data).getElementById("api").hasClass("failing")).toBe(false);
  });

  it("[8.5:AC-1] marks card-network Third-Party with a double amber ring", () => {
    const node = model(data).getElementById("card-network");
    expect(node.hasClass("third-party")).toBe(true);
    expect(node.style("border-style")).toBe("double");
  });

  it("gives a Failing Third-Party Component the failing ring and an amber outline", () => {
    const copy = structuredClone(data);
    copy.business_services[0].dependencies.find((d) => d.component === "card-network")!.status = "Failing";
    const node = model(copy).getElementById("card-network");
    expect(node.style("border-style")).toBe("solid");
    expect(node.style("outline-width")).toBe("3px");
  });

  it("[8.5:AC-1] dashes the hidden coupling edge only", () => {
    const cy = model(data);
    const hidden = cy.edges(".hidden");
    expect(hidden).toHaveLength(data.edges.filter((e) => e.hidden_coupling).length);
    expect(hidden[0].style("line-style")).toBe("dashed");
    expect(cy.edges().not(".hidden")[0].style("line-style")).toBe("solid");
  });

  it("[8.5:AC-3] never gives a larger Blast Radius a smaller dot", () => {
    const cy = model(data);
    const sized = data.components.map((c) => ({
      r: c.blast_radius.length,
      w: cy.getElementById(c.id).width(),
    }));
    expect(new Set(sized.map((s) => s.r)).size).toBeGreaterThan(1);
    const byRadius = [...sized].sort((a, b) => a.r - b.r);
    const widths = byRadius.map((s) => s.w);
    expect(widths).toEqual([...widths].sort((a, b) => a - b));
    // Equal counts share a size and different counts never do.
    expect(new Set(sized.map((s) => s.w)).size).toBe(new Set(sized.map((s) => s.r)).size);
  });

  it("sizes a dot as 24 + 12 * count, with no ceiling", () => {
    const copy = structuredClone(data);
    copy.components[0].blast_radius = Array.from({ length: 10 }, (_, i) => `s${i}`);
    copy.components[1].blast_radius = Array.from({ length: 12 }, (_, i) => `s${i}`);
    const cy = model(copy);
    const w10 = cy.getElementById(copy.components[0].id).width();
    const w12 = cy.getElementById(copy.components[1].id).width();
    expect(w10).toBe(24 + 12 * 10);
    expect(w12).toBe(24 + 12 * 12);
    expect(w12).toBeGreaterThan(w10);
  });

  it("colours the rings from the palette", () => {
    const rgb = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
      return `rgb(${r},${g},${b})`;
    };
    const norm = (v: string) => v.replace(/\s/g, "");
    const cy = model(data);
    expect(norm(cy.getElementById("redis").style("border-color"))).toBe(rgb(FAILING));
    expect(norm(cy.getElementById("card-network").style("border-color"))).toBe(rgb(ACCENT));
    const copy = structuredClone(data);
    copy.business_services[0].dependencies.find((d) => d.component === "card-network")!.status = "Failing";
    const both = model(copy).getElementById("card-network");
    expect(norm(both.style("outline-color"))).toBe(rgb(ACCENT));
  });

  it("builds nothing for an empty export", () => {
    const empty = { ...data, components: [], edges: [] };
    expect(graphElements(empty)).toEqual([]);
  });
});

describe("component detail", () => {
  const data = fixture("graph");

  it("[8.5:AC-2] lists both Business Services for postgres", () => {
    const detail = componentDetail(data, "postgres")!;
    expect(detail.blastRadius).toBe(2);
    expect(detail.services.map((s) => s.name)).toEqual(["Make a payment", "View balance"]);
    expect(detail.services.map((s) => s.status)).toEqual(["Untested", null]);
  });

  it("returns null for an unknown id", () => {
    expect(componentDetail(data, "nope")).toBeNull();
  });
});

describe("graph view", () => {
  const data = fixture("graph");
  let root: HTMLElement;
  beforeEach(() => {
    document.body.innerHTML = '<div id="app"></div>';
    root = document.getElementById("app")!;
  });

  it("[8.5:AC-2] switches from the rail and fills the panel on selection", () => {
    render(root, data, { headless: true });
    button(views(root), "Graph").click();
    expect(currentView(root)).toBe("Graph");
    const picker = [...root.querySelectorAll<HTMLButtonElement>(".component-picker button")];
    expect(picker).toHaveLength(data.components.length);
    picker.find((b) => b.textContent === "postgres")!.click();
    const panel = detail(root);
    expect(panel.querySelector("h2")?.textContent).toBe("postgres");
    expect(panel.querySelector(".blast-radius")?.textContent).toBe("Blast Radius 2");
    expect(panel.textContent).toContain("Make a payment");
    expect(panel.textContent).toContain("View balance");
    expect(panel.textContent).toContain("not a Critical Dependency");
  });

  it("shows Untested without a record link and a link when evidenced", () => {
    render(root, data, { view: "graph", headless: true });
    const pick = (id: string) =>
      [...root.querySelectorAll<HTMLButtonElement>(".component-picker button")]
        .find((b) => b.textContent === id)!
        .click();
    pick("postgres");
    expect(detail(root).querySelector(".status")?.textContent).toBe("Untested");
    expect(detail(root).querySelector("a")).toBeNull();
    pick("redis");
    expect(detail(root).querySelector(".status")?.textContent).toBe("Failing");
    expect(detail(root).querySelector("a")).not.toBeNull();
  });

  it("says so when there are no Components", () => {
    render(root, { ...data, components: [], edges: [] }, { view: "graph", headless: true });
    expect(root.querySelector(".empty")?.textContent).toBe("No Components in the export");
  });

  it("returns to Tolerance from the graph view", () => {
    render(root, data, { view: "graph", headless: true });
    expect(image(root, "Dependency graph")).not.toBeNull();
    button(views(root), "Tolerance").click();
    expect(root.querySelector("h1")?.textContent).toBe(headline(data));
    expect(image(root, "Dependency graph")).toBeNull();
    expect(currentView(root)).toBe("Tolerance");
  });

  it("shows the empty prompt again when the selection is cleared", () => {
    const seen: (string | null)[] = [];
    const graph = mountGraph(document.createElement("div"), data, (id) => seen.push(id), { headless: true });
    graph.select("redis");
    graph.clear();
    expect(seen).toEqual(["redis", null]);
    graph.destroy();
    render(root, data, { view: "graph", headless: true });
    const first = root.querySelector<HTMLButtonElement>(".component-picker button")!;
    first.click();
    expect(detail(root).querySelector(".empty")).toBeNull();
    first.click();
    expect(detail(root).querySelector(".empty")?.textContent).toContain("Select a Component");
  });

  it("mountGraph reports selection", () => {
    const seen: (string | null)[] = [];
    const graph = mountGraph(document.createElement("div"), data, (id) => seen.push(id), { headless: true });
    graph.select("redis");
    expect(seen).toEqual(["redis"]);
    graph.destroy();
  });
});
