import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import type { SiteData } from "../src/generated/site-data";
import { render, renderLoading, STATUS_MARKS } from "../src/render";
import { currentView, detail, region, views } from "./support/dom";

function fixture(name: string): SiteData {
  return JSON.parse(readFileSync(resolve(process.cwd(), "test/fixtures", `${name}.json`), "utf8"));
}

let root: HTMLElement;
beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
  root = document.getElementById("app")!;
});

const texts = (sel: string) => [...root.querySelectorAll(sel)].map((n) => n.textContent);

describe("overview", () => {
  it("renders the shell: rail, figures strip, content, detail panel", () => {
    render(root, fixture("overview"));
    expect(views(root)).not.toBeNull();
    expect(region(root, "Coverage")).not.toBeNull();
    expect(region(root, "Concentration Risks")).not.toBeNull();
    expect(root.querySelectorAll("main")).toHaveLength(1);
    expect(detail(root)).not.toBeNull();
    expect(currentView(root)).toBe("Overview");
  });

  it("[8.4:AC-1] shows all four marks, distinct, with date and record id of evidence", () => {
    const data = fixture("overview");
    render(root, data);
    const deps = data.business_services.flatMap((s) => s.dependencies);
    expect(new Set(texts(".mark"))).toEqual(new Set(Object.values(STATUS_MARKS)));
    expect(new Set(Object.values(STATUS_MARKS)).size).toBe(4);
    const items = [...root.querySelectorAll("li.dependency")];
    expect(items).toHaveLength(deps.length);
    items.forEach((item, i) => {
      const ev = deps[i].evidence;
      expect(item.querySelector(".date")?.textContent).toBe(ev ? ev.recorded_at.slice(0, 10) : "");
      expect(item.querySelector(".record-id")?.textContent).toBe(ev ? ev.record_id : "");
    });
    expect(texts(".date")).toContain("2026-12-09");
  });

  it("[8.4:AC-1] prints an aborted run's Disruption as exported, beside Impact Tolerance", () => {
    render(root, fixture("overview"));
    expect(root.querySelector(".disruption")?.textContent).toBe("at least 190 s");
    expect(root.querySelector(".impact-tolerance")?.textContent).toBe("180 s");
  });

  it("[8.4:AC-1] lists Concentration Risks and Third-Party apart", () => {
    render(root, fixture("overview"));
    expect([...region(root, "Concentration Risks").querySelectorAll(".risk-component")].map((n) => n.textContent)).toEqual([
      "api",
      "ledger-svc",
      "postgres",
    ]);
    expect(texts(".third-party .risk-component")).toEqual(["card-network"]);
  });

  it("[8.4:AC-1] shows an empty ledger as Untested with no date and Disruption Not measured", () => {
    render(root, fixture("empty-ledger"));
    expect(new Set(texts(".dependency .status"))).toEqual(new Set(["Untested"]));
    expect(new Set(texts(".dependency .date"))).toEqual(new Set([""]));
    expect(root.querySelector(".disruption")?.textContent).toBe("Not measured");
  });

  it("shows the loading state", () => {
    renderLoading(root, "site-data.json");
    expect(root.querySelector(".loading")?.textContent).toBe("Loading site-data.json");
  });
});
