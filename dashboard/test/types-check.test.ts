// @vitest-environment node
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const script = resolve(process.cwd(), "scripts/types.mjs");
const committed = resolve(process.cwd(), "../schemas/site-data.schema.json");
const check = (...args: string[]) =>
  spawnSync(process.execPath, [script, "--check", ...args], { encoding: "utf8" });

describe("types:check", () => {
  it("[8.1:AC-3] exits zero on the committed schema", () => {
    expect(check().status).toBe(0);
  });

  it("[8.1:AC-3] exits non-zero when a schema field is renamed", () => {
    const dir = mkdtempSync(join(tmpdir(), "schema-"));
    try {
      const copy = join(dir, "site-data.schema.json");
      copyFileSync(committed, copy);
      writeFileSync(copy, readFileSync(copy, "utf8").replaceAll('"coverage"', '"coverage_renamed"'));
      const result = check(copy);
      expect(result.status).not.toBe(0);
      expect(result.stderr).toContain("npm run types");
    } finally {
      rmSync(dir, { recursive: true });
    }
  });
});
