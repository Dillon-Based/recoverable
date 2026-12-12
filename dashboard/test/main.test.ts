import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { alerts } from "./support/dom";

const app = () => document.getElementById("app")!;
const coverage = () => app().querySelector<HTMLElement>('section[aria-label="Coverage"]');

async function loadPage(): Promise<void> {
  vi.resetModules();
  await import("../src/main");
  // Ready when the page shows either outcome: an error alert or the Coverage figure.
  await vi.waitFor(() => expect(alerts(app()).length > 0 || coverage() !== null).toBe(true));
}

beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
});
afterEach(() => vi.unstubAllGlobals());

describe("main", () => {
  it("[8.1:AC-1] renders Coverage and statuses from a 200 response", async () => {
    const body = readFileSync(resolve(process.cwd(), "test/fixtures/all-states.json"), "utf8");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status: 200 })));
    await loadPage();
    const data = JSON.parse(body);
    expect(coverage()?.querySelector("p")?.textContent).toBe(data.coverage.text);
    const statuses = [...document.querySelectorAll("li .status")].map((n) => n.textContent);
    expect(statuses).toEqual(
      data.business_services.flatMap((s: any) => s.dependencies.map((d: any) => d.status)),
    );
    expect(alerts(app())).toEqual([]);
  });

  it("[8.1:AC-1] fetches only ./data/site-data.json", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);
    await loadPage();
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith("./data/site-data.json");
  });

  it("shows an error message on a non-200 response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("", { status: 500 })));
    await loadPage();
    expect(alerts(app()).map((a) => a.textContent).join()).toContain("site-data.json");
  });

  it("shows an error message when fetch rejects, without throwing", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("network down")));
    await loadPage();
    expect(alerts(app()).map((a) => a.textContent).join()).toContain("site-data.json");
  });
});
