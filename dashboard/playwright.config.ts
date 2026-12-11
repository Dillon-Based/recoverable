import { defineConfig } from "@playwright/test";

// One smoke test against `vite preview` of the built site (P2-016). Build it first with
// `./scripts/build-pages.sh`; `make dashboard-smoke` does both. An already running
// `make dashboard-preview` is reused.
export default defineConfig({
  testDir: "e2e",
  reporter: "list",
  use: { baseURL: "http://localhost:4173" },
  webServer: {
    command: "npm run preview",
    url: "http://localhost:4173/",
    reuseExistingServer: true,
  },
});
