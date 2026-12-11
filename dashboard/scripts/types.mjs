// Generates src/generated/site-data.ts from the schema; with --check, fails on any difference.
import { compileFromFile } from "json-schema-to-typescript";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// An optional path (argument or SCHEMA_PATH) replaces the committed schema, for the drift test.
const schema =
  process.argv.slice(2).find((a) => !a.startsWith("--")) ??
  process.env.SCHEMA_PATH ??
  fileURLToPath(new URL("../../schemas/site-data.schema.json", import.meta.url));
const target = fileURLToPath(new URL("../src/generated/site-data.ts", import.meta.url));
const banner =
  "/* Generated from schemas/site-data.schema.json by `npm run types`. Generated, do not edit. */";

const fresh = await compileFromFile(schema, { bannerComment: banner });

if (process.argv.includes("--check")) {
  let committed = "";
  try {
    committed = readFileSync(target, "utf8");
  } catch {
    // a missing file counts as drift
  }
  if (committed !== fresh) {
    console.error(
      "dashboard/src/generated/site-data.ts differs from schemas/site-data.schema.json. Run `npm run types` and commit the result.",
    );
    process.exit(1);
  }
  console.log("generated types match the schema");
} else {
  writeFileSync(target, fresh);
}
