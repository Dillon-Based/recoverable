import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import type { SiteData } from "../src/generated/site-data";
import { CONTROL_MARKS, NO_CONTROLS, render } from "../src/render";

function fixture(name: string): SiteData {
  return JSON.parse(readFileSync(resolve(process.cwd(), "test/fixtures", `${name}.json`), "utf8"));
}

let root: HTMLElement;
beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
  root = document.getElementById("app")!;
});

const rows = () => [...root.querySelectorAll<HTMLElement>("li.control")];
const status = (row: HTMLElement) => row.querySelector(".status")?.textContent;

describe("control status view", () => {
  it("[8.6:verify] shows Evidenced, Lapsed and No Evidence as exported (P2-015)", () => {
    render(root, fixture("controls"), { view: "controls" });
    expect(rows().map(status)).toEqual(["Evidenced", "Lapsed", "No Evidence"]);
  });

  it("gives each status a different mark that is not colour alone", () => {
    render(root, fixture("controls"), { view: "controls" });
    const marks = rows().map((r) => r.querySelector(".mark")?.textContent);
    expect(marks).toEqual([CONTROL_MARKS.Evidenced, CONTROL_MARKS.Lapsed, CONTROL_MARKS["No Evidence"]]);
    expect(new Set(marks).size).toBe(3);
  });

  it("groups Controls by framework", () => {
    render(root, fixture("controls"), { view: "controls" });
    const groups = [...root.querySelectorAll<HTMLElement>(".control-group")];
    expect(groups.map((g) => g.dataset.framework)).toEqual(["DORA", "NIST-CSF-2.0"]);
    expect(groups.map((g) => g.querySelectorAll("li.control").length)).toEqual([2, 1]);
  });

  it("[8.6:verify] prints the latest record date and links each record id", () => {
    const data = fixture("controls");
    render(root, data, { view: "controls" });
    const [evidenced, lapsed, none] = rows();
    expect(evidenced.querySelector(".date")?.textContent).toBe("2026-11-10");
    expect(lapsed.querySelector(".date")?.textContent).toBe("2026-08-12");
    expect([...evidenced.querySelectorAll("a.record-link")].map((a) => a.textContent)).toEqual([
      "exp-30d-a",
      "exp-30d-b",
    ]);
    expect(evidenced.querySelector<HTMLAnchorElement>("a.record-link")?.href).toMatch(/^https:\/\//);
    expect(none.querySelector(".date")?.textContent).toBe("No record");
    expect(none.querySelectorAll("a")).toHaveLength(0);
  });

  it("[8.6:verify] filters by status", () => {
    render(root, fixture("controls"), { view: "controls" });
    const button = (name: string) =>
      [...root.querySelectorAll<HTMLButtonElement>(".control-filters button")].find((b) => b.textContent === name)!;
    button("Lapsed").click();
    expect(rows().map(status)).toEqual(["Lapsed"]);
    expect(button("Lapsed").getAttribute("aria-pressed")).toBe("true");
    expect(root.querySelectorAll(".control-group")).toHaveLength(1);
    button("All").click();
    expect(rows()).toHaveLength(3);
  });

  it("says so when the filter matches nothing or the export has no Controls", () => {
    const data = fixture("controls");
    data.controls = data.controls.filter((c) => c.status !== "Lapsed");
    render(root, data, { view: "controls" });
    [...root.querySelectorAll<HTMLButtonElement>(".control-filters button")]
      .find((b) => b.textContent === "Lapsed")!
      .click();
    expect(root.querySelector(".control-groups .empty")?.textContent).toBe("No Controls are Lapsed");
    render(root, fixture("overview"), { view: "controls" });
    expect(root.querySelector(".content .empty")?.textContent).toBe(NO_CONTROLS);
  });

  it("opens from the rail", () => {
    render(root, fixture("controls"));
    const item = [...root.querySelectorAll<HTMLElement>(".rail li")].find((li) => li.textContent === "Control status")!;
    expect(item.getAttribute("aria-disabled")).toBeNull();
    item.querySelector("button")!.click();
    expect(root.querySelector("h1")?.textContent).toBe("Control status");
    expect(root.querySelector(".rail li[aria-current=page]")?.textContent).toBe("Control status");
  });
});
