import { defineConfig } from "vitest/config";

export default defineConfig({
  base: "./",
  // The site root: scripts/build-pages.sh writes data/ and report/ beside it and passes --emptyOutDir false.
  build: { outDir: "../site", emptyOutDir: false },
  preview: { port: 4173, strictPort: true },
  test: { environment: "jsdom", include: ["test/**/*.test.ts"] },
});
