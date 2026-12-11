import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import type { SiteData, SloView } from "../src/generated/site-data";
import { NO_SLOS, render, SLO_MARKS } from "../src/render";

const read = (path: string) => readFileSync(resolve(process.cwd(), path), "utf8");
const overview = (): SiteData => JSON.parse(read("test/fixtures/overview.json"));

let root: HTMLElement;
beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
  root = document.getElementById("app")!;
});

function withSlos(slos: SloView[]): SiteData {
  return { ...overview(), slos };
}
const slo = (over: Partial<SloView>): SloView => ({
  id: "check-latency",
  name: "Check latency",
  target: 0.95,
  attainment: 0.97,
  remaining_budget: 0.6,
  seeded: true,
  ...over,
});
const tile = (id = "check-latency") => root.querySelector<HTMLElement>(`[data-testid="slo-${id}"]`)!;

describe("pipeline SLO panel", () => {
  it("renders one seeded tile per exported SLO with exported figures", () => {
    render(root, overview());
    const tiles = [...root.querySelectorAll<HTMLElement>('[data-testid^="slo-"]')];
    expect(tiles).toHaveLength(3);
    for (const t of tiles) {
      expect(t.dataset.seeded).toBe("true");
      expect(t.querySelector(".slo-seeded")?.textContent).toBe("Seeded");
    }
    const t = tile();
    expect(t.textContent).toContain("Check latency");
    expect(t.querySelector(".slo-target")?.textContent).toBe("95%");
    expect(t.querySelector(".slo-attainment")?.textContent).toBe("97%");
    expect(t.querySelector(".slo-budget")?.textContent).toBe("40%");
    expect(t.querySelector<HTMLElement>(".slo-fill")?.style.width).toBe("40%");
  });

  it("shows no Seeded label when unseeded", () => {
    render(root, withSlos([slo({ seeded: false })]));
    expect(tile().dataset.seeded).toBe("false");
    expect(root.querySelector(".slo-seeded")).toBeNull();
  });

  it("marks an exhausted budget", () => {
    render(root, withSlos([slo({ remaining_budget: 0 })]));
    expect(tile().querySelector(".slo-budget")?.textContent).toBe("0%");
    expect(tile().querySelector<HTMLElement>(".slo-fill")?.style.width).toBe("0%");
    expect(tile().querySelector(".slo-flag")?.textContent).toBe(`${SLO_MARKS.Exhausted}Exhausted`);
  });

  it("marks a low budget differently from exhausted, and none when healthy", () => {
    render(root, withSlos([slo({ id: "a", remaining_budget: 0.1 }), slo({ id: "b", remaining_budget: 0.6 })]));
    expect(tile("a").querySelector(".slo-flag")?.textContent).toBe(`${SLO_MARKS.Low}Low`);
    expect(SLO_MARKS.Low).not.toBe(SLO_MARKS.Exhausted);
    expect(tile("b").querySelector(".slo-flag")).toBeNull();
  });

  it("prints No data when there are no points", () => {
    render(root, withSlos([slo({ attainment: null })]));
    expect(tile().querySelector(".slo-attainment")?.textContent).toBe("No data");
  });

  it("says so when there are no SLOs", () => {
    render(root, withSlos([]));
    expect(root.querySelector(".slo-panel .empty")?.textContent).toBe(NO_SLOS);
  });
});

describe("pipeline SLO panel contrast", () => {
  const css = read("src/style.css");
  const tokens: Record<string, string> = {};
  for (const m of css.matchAll(/--([a-z]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) tokens[m[1]] = m[2];
  const lum = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a: string, b: string) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  // Text colours (`color:`) in the .slo rules only; borders and fills are not text.
  const used = new Set<string>();
  for (const rule of css.matchAll(/(\.slo[^{]*)\{([^}]*)\}/g)) {
    for (const m of rule[2].matchAll(/(?:^|[\s;])color:\s*var\(--([a-z]+)\)/g)) used.add(m[1]);
  }
  it("uses at least one colour token", () => expect(used.size).toBeGreaterThan(0));
  for (const name of used) {
    for (const bg of ["ground", "panel"]) {
      it(`${name} on ${bg} meets AA`, () => {
        expect(ratio(tokens[name], tokens[bg])).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
});
