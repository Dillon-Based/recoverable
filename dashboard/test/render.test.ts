import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import type { SiteData } from "../src/generated/site-data";
import { render, renderError, STATUS_MARKS } from "../src/render";
import { alerts, region } from "./support/dom";

function fixture(name: string): SiteData {
  return JSON.parse(readFileSync(resolve(process.cwd(), "test/fixtures", `${name}.json`), "utf8"));
}

let root: HTMLElement;
beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
  root = document.getElementById("app")!;
});

describe("render", () => {
  it("[8.1:AC-2] prints the exported Coverage text", () => {
    const data = fixture("all-states");
    render(root, data);
    expect(region(root, "Coverage").querySelector("p")?.textContent).toBe(data.coverage.text);
  });

  it("[8.1:AC-2] prints every Dependency Status with its mark", () => {
    const data = fixture("all-states");
    render(root, data);
    const items = [...root.querySelectorAll("li.dependency")];
    const expected = data.business_services.flatMap((s) => s.dependencies);
    expect(items).toHaveLength(expected.length);
    expect(new Set(expected.map((d) => d.status))).toEqual(
      new Set(["Untested", "Passing", "Failing", "Stale"]),
    );
    items.forEach((item, i) => {
      expect(item.querySelector(".component")?.textContent).toBe(expected[i].component);
      expect(item.querySelector(".status")?.textContent).toBe(expected[i].status);
      expect(item.querySelector(".mark")?.textContent).toBe(STATUS_MARKS[expected[i].status]);
    });
  });

  it("gives each status a different mark", () => {
    expect(new Set(Object.values(STATUS_MARKS)).size).toBe(4);
  });

  it("lists a service with no dependencies and says so", () => {
    render(root, fixture("no-dependencies"));
    expect(root.textContent).toContain("View balance");
    expect(root.querySelector(".service .empty")?.textContent).toBe("No Critical Dependencies");
    expect(root.querySelectorAll(".service li")).toHaveLength(0);
  });

  it("shows a plain error naming the file", () => {
    renderError(root, "site-data.json", "HTTP 404");
    expect(alerts(root).map((a) => a.textContent)).toEqual(["Could not load site-data.json: HTTP 404"]);
  });
});
