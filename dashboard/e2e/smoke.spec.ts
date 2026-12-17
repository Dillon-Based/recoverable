import { readdirSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

type SiteData = { coverage: { text: string }; forecasts: unknown[] };

async function siteData(page: Page, path: string): Promise<SiteData> {
  const response = await page.request.get(path);
  expect(response.status(), path).toBe(200);
  return (await response.json()) as SiteData;
}

// Counted from the committed ledger, not from the export under test. CI adds records over time.
const committedForecasts = readdirSync(new URL("../../evidence/ledger", import.meta.url), {
  recursive: true,
  encoding: "utf8",
}).filter((name) => name.includes("-forecast-")).length;

test.describe("built site smoke", () => {
  test("[8.1:AC-1] the dashboard renders the exported Coverage once its data has loaded", async ({ page }) => {
    // Register the wait before navigating, so a fast response cannot be missed.
    const data = page.waitForResponse("**/data/site-data.json");
    await page.goto("/");
    const response = await data;
    expect(response.status()).toBe(200);
    const exported = (await response.json()) as SiteData;

    const coverage = page.getByRole("region", { name: "Coverage" });
    await expect(coverage.getByText(exported.coverage.text, { exact: true })).toBeVisible();
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  test("[8.1:AC-1] the report shows its heading and the exported Coverage", async ({ page }) => {
    const exported = await siteData(page, "/report/data/site-data.json");

    await page.goto("/report/");

    await expect(page.getByRole("heading", { level: 1, name: "Recoverable report" })).toBeVisible();
    await expect(page.locator('[data-coverage="overall"]')).toHaveText(exported.coverage.text);
  });

  test("[15.6:AC-1][15.6:verify] the rail opens Changes with the stand-in banner", async ({ page }) => {
    const exported = await siteData(page, "/data/site-data.json");

    const data = page.waitForResponse("**/data/site-data.json");
    await page.goto("/");
    await data;
    await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Changes" }).click();

    await expect(page.getByRole("heading", { level: 1, name: "What each change puts at risk" })).toBeVisible();
    const panel = page.getByRole("region", { name: "Changes", exact: true });
    await expect(panel.getByText("Experiments stand in for incidents")).toBeVisible();
    expect(committedForecasts).toBeGreaterThan(0);
    expect(exported.forecasts).toHaveLength(committedForecasts);
    // The fallback block is an article too; a Forecast Record's is headed by its pull request.
    const records = panel.getByRole("article").filter({ has: page.getByRole("heading", { name: /^PR #\d+/ }) });
    await expect(records).toHaveCount(committedForecasts);
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  // P2-016: the built pages make only static-file requests, every one to the page's own origin.
  test("[8.1:AC-1][8.7:verify] the dashboard and the report make only same-origin static GET requests", async ({ page, baseURL }) => {
    const origin = new URL(baseURL!).origin;
    const requests: { method: string; url: string }[] = [];
    const failed: string[] = [];
    page.on("request", (request) => requests.push({ method: request.method(), url: request.url() }));
    page.on("response", (response) => {
      if (response.status() !== 200) failed.push(`${response.status()} ${response.url()}`);
    });

    const data = page.waitForResponse("**/data/site-data.json");
    await page.goto("/");
    await data;
    await page.goto("/report/");
    await page.waitForLoadState("load");

    expect(failed).toEqual([]);
    expect(requests.map((r) => new URL(r.url).pathname)).toEqual(
      expect.arrayContaining(["/", "/data/site-data.json", "/report/"]),
    );
    for (const { method, url } of requests) {
      const parsed = new URL(url);
      expect(parsed.origin, `${method} ${url}`).toBe(origin);
      expect(method, url).toBe("GET");
      expect(parsed.search, url).toBe("");
      expect(parsed.pathname, url).toMatch(/^\/$|^\/report\/$|\.(html|js|css|json|svg|png|ico|woff2?)$/);
    }
  });
});
