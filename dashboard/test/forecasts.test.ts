import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import type { SiteData } from "../src/generated/site-data";
import {
  HYPOTHETICAL,
  NO_COST,
  NO_DURATIONS,
  NO_FALLBACK,
  NO_FORECASTS,
  NO_TOLERANCE,
  render,
  STAND_IN,
  UNMATCHED,
} from "../src/render";
import { button, currentView, region, views } from "./support/dom";

function fixture(): SiteData {
  return JSON.parse(readFileSync(resolve(process.cwd(), "test/fixtures/forecasts.json"), "utf8"));
}

let root: HTMLElement;
beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
  root = document.getElementById("app")!;
});

const open = (data: SiteData = fixture()) => render(root, data, { view: "forecasts" });
const blocks = () => [...root.querySelectorAll<HTMLElement>("article.forecast")];
const rows = (label: string) => [...region(root, label).querySelectorAll<HTMLElement>("tbody tr")];
const cells = (row: HTMLElement) => [...row.children].map((c) => c.textContent);

describe("forecasts view", () => {
  it("[15.6:AC-1][15.6:verify] opens from the rail with the stand-in banner", () => {
    render(root, fixture());
    button(views(root), "Changes").click();
    expect(root.querySelector("h1")?.textContent).toBe("What each change puts at risk");
    expect(currentView(root)).toBe("Changes");
    expect(region(root, "Changes").querySelector(".stand-in")?.textContent).toBe(STAND_IN);
    expect(root.querySelectorAll('[role="alert"]')).toHaveLength(0);
  });

  it("heads each record with its PR, merge commit, date and tier", () => {
    open();
    expect(blocks().map((b) => b.querySelector("h2")?.textContent)).toEqual(["PR #41", "PR #42"]);
    expect(blocks()[0].querySelector(".forecast-meta")?.textContent).toBe(
      "Merge commit 0c0d5918a1b2c3d4e5f60718293a4b5c6d7e8f90 · as of 2026-12-11 · Change Risk Tier High",
    );
  });

  it("[15.6:AC-2][15.6:verify] puts predicted durations, with their labels, beside each measured one in the same row", () => {
    open();
    const [matched] = rows("PR #41 durations");
    expect(cells(matched).slice(0, 5)).toEqual([
      "make-a-payment",
      "postgres",
      "0 s (measured; no customer impact)",
      "90–270 s (assumed)",
      "360–900 s (unmeasured)",
    ]);
    const measured = [...matched.querySelectorAll(".measured li")];
    expect(measured[0].textContent).toBe("142.5 s 2026-12-12 01M9EB833E2B9SVXRGS3V9ZF31");
    const link = measured[0].querySelector<HTMLAnchorElement>("a.record-link")!;
    expect(link.href).toMatch(/^https:\/\//);
    expect(link.target).toBe("_blank");
    expect(link.rel).toBe("noopener");
  });

  it("reads an aborted measurement as a lower bound", () => {
    open();
    const seconds = [...rows("PR #41 durations")[0].querySelectorAll(".measured .seconds")];
    expect(seconds.map((s) => s.textContent)).toEqual(["142.5 s", "at least 190 s"]);
  });

  it("[15.6:verify] says Unmatched when nothing was measured", () => {
    open();
    expect(rows("PR #41 durations")[1].querySelector(".measured")?.textContent).toBe(UNMATCHED);
  });

  it("[15.6:AC-2][15.6:verify] puts each money range in a row with the minutes beyond Impact Tolerance", () => {
    open();
    const [expected, worst] = rows("PR #41 cost");
    expect(cells(expected).slice(0, 2)).toEqual(["Expected cost", "USD 1,234.00–5,678.50 (assumed)"]);
    expect([...expected.querySelectorAll(".breach")[0].children].map((c) => c.textContent)).toEqual([
      "Contained 0 min",
      "Likely <0.1–1.5 min",
      "Bad 3–12 min",
    ]);
    expect(cells(worst)).toEqual([
      "Worst case (bad, not weighted)",
      "USD 9,000.00–9,000.00 (unmeasured)",
      "Bad 3–12 min",
      NO_TOLERANCE,
    ]);
  });

  it("rounds an exact tie as the PR comment does", () => {
    const data = fixture();
    data.forecasts[0].cost!.services[0].bad = { low_s: 15, high_s: 45 };
    open(data);
    expect(rows("PR #41 cost")[1].querySelector(".breach")?.textContent).toBe("Bad 0.2–0.8 min");
  });

  it("says there is no Impact Tolerance when the breaches are null", () => {
    open();
    const priced = rows("PR #41 cost");
    expect(priced).toHaveLength(2);
    for (const row of priced) {
      expect(row.querySelectorAll(".breach")[1].textContent).toBe(NO_TOLERANCE);
    }
  });

  it("names a Business Service with no pricing", () => {
    open();
    const notes = [...blocks()[0].querySelectorAll(".unpriced")].map((n) => n.textContent);
    expect(notes).toHaveLength(1);
    expect(notes[0]).toMatch(/^view-statement has no pricing entry/);
  });

  it("says so when a record has no cost and no pairs, and draws no table", () => {
    open();
    const [, bare] = blocks();
    expect([...bare.querySelectorAll(".empty")].map((p) => p.textContent)).toEqual([NO_COST, NO_DURATIONS]);
    expect(bare.querySelectorAll("table")).toHaveLength(0);
  });

  it("[15.6:verify] keeps the banner and says there are no records when the export has none", () => {
    const data = fixture();
    data.forecasts = [];
    open(data);
    expect(root.querySelector(".stand-in")?.textContent).toBe(STAND_IN);
    expect(root.querySelector(".forecasts .empty")?.textContent).toBe(NO_FORECASTS);
    expect(blocks()).toHaveLength(0);
  });

  it("wraps each table in a focusable, labelled region", () => {
    open();
    const wraps = [...root.querySelectorAll<HTMLElement>(".table-scroll")];
    expect(wraps.map((w) => [w.getAttribute("aria-label"), w.tabIndex])).toEqual([
      ["Redis fallback cost", 0],
      ["Redis fallback durations", 0],
      ["PR #41 cost", 0],
      ["PR #41 durations", 0],
    ]);
  });
});

describe("redis fallback comparison", () => {
  const fallbackRows = () => rows("Redis fallback cost");

  it("shows both tiers, expected costs and the difference, each beside its minutes beyond tolerance", () => {
    open();
    const [without, withIt, difference] = fallbackRows();
    expect(cells(without).slice(0, 3)).toEqual(["Without fallback", "Medium", "USD 30.57\u2013927.98 (assumed)"]);
    expect(cells(withIt).slice(0, 3)).toEqual([
      "With hypothetical fallback",
      "Low",
      "USD 2.21\u2013116.88 (assumed)",
    ]);
    expect(cells(difference).slice(0, 3)).toEqual([
      "Difference (without \u2212 with)",
      "",
      "USD 28.36\u2013811.10 (assumed)",
    ]);
    const lines = (row: HTMLElement) => [...row.querySelectorAll(".breach div")].map((d) => d.textContent);
    expect(lines(without)).toEqual(["Contained 0.2 min", "Likely 0.7\u20136.2 min", "Bad 4.2\u20139.2 min"]);
    expect(lines(withIt)[0]).toBe("Contained 0 min");
    expect(lines(difference)).toEqual([
      ...lines(without).map((l) => `Without: ${l}`),
      ...lines(withIt).map((l) => `With: ${l}`),
    ]);
  });

  it("labels only the with-fallback duration hypothetical, and links only the ledger record", () => {
    open();
    expect(root.querySelector(".fallback .hypothetical")?.textContent).toBe(HYPOTHETICAL);
    const [without, withIt] = rows("Redis fallback durations");
    expect(without.querySelector(".contained")?.textContent).toBe("62.5 s (measured)");
    expect(withIt.querySelector(".contained")?.textContent).toBe("23 s (hypothetical)");
    const labelled = [...root.querySelectorAll("td")].filter((c) => c.textContent?.includes("(hypothetical)"));
    expect(labelled).toHaveLength(1);
    expect(without.querySelector(".source a.record-link")).not.toBeNull();
    expect(withIt.querySelector(".source a")).toBeNull();
    expect(withIt.querySelector(".source")?.textContent).toContain("not in the Evidence Ledger");
  });

  it("sits above the record tables", () => {
    open();
    const first = root.querySelector(".forecasts article")!;
    expect(first.className).toBe("fallback");
  });

  it("says there is no comparison when the export has none", () => {
    const data = fixture();
    data.fallback = null;
    open(data);
    expect(root.querySelector(".no-fallback")?.textContent).toBe(NO_FALLBACK);
    expect(root.querySelector(".fallback")).toBeNull();
    expect(blocks()).toHaveLength(2);
  });
});
