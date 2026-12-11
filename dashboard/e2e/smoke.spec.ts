import { expect, test } from "@playwright/test";

// P2-016: the built page makes only static-file requests, every one to the page's own origin.
test("[8.1:AC-1][8.7:verify] the dashboard and the report load with only same-origin static requests", async ({ page, baseURL }) => {
  const origin = new URL(baseURL!).origin;
  const requests: { method: string; url: string }[] = [];
  const failed: string[] = [];
  page.on("request", (request) => requests.push({ method: request.method(), url: request.url() }));
  page.on("response", (response) => {
    if (response.status() !== 200) failed.push(`${response.status()} ${response.url()}`);
  });

  await page.goto("/");
  await expect(page.locator(".error")).toHaveCount(0);
  await expect(page.locator(".coverage-text")).not.toHaveText("");

  await page.goto("/report/");
  await expect(page.locator("body")).not.toBeEmpty();
  expect(failed).toEqual([]);

  expect(requests.length).toBeGreaterThan(0);
  for (const { method, url } of requests) {
    const parsed = new URL(url);
    expect(parsed.origin, `${method} ${url}`).toBe(origin);
    expect(method, url).toBe("GET");
    expect(parsed.search, url).toBe("");
    expect(parsed.pathname, url).toMatch(/^\/$|^\/report\/$|\.(html|js|css|json|svg|png|ico|woff2?)$/);
  }
  expect(requests.map((r) => new URL(r.url).pathname)).toContain("/data/site-data.json");
});
