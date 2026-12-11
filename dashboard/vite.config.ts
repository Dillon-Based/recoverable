import { defineConfig } from "vitest/config";

export default defineConfig({
  base: "./",
  build: { outDir: "../site/dashboard", emptyOutDir: true },
  test: { environment: "jsdom", include: ["test/**/*.test.ts"] },
});
