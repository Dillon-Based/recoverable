import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

async function loadPage(): Promise<void> {
  vi.resetModules();
  await import("../src/main");
  await vi.waitFor(() => expect(document.querySelector("#app .error, #app .coverage")).not.toBeNull());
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
    expect(document.querySelector(".coverage-text")?.textContent).toBe(data.coverage.text);
    const statuses = [...document.querySelectorAll("li .status")].map((n) => n.textContent);
    expect(statuses).toEqual(
      data.business_services.flatMap((s: any) => s.dependencies.map((d: any) => d.status)),
    );
    expect(document.querySelector(".error")).toBeNull();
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
    expect(document.querySelector(".error")?.textContent).toContain("site-data.json");
  });

  it("shows an error message when fetch rejects, without throwing", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("network down")));
    await loadPage();
    expect(document.querySelector(".error")?.textContent).toContain("site-data.json");
  });
});
