import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { AA_NORMAL_TEXT, colourTokens, contrastRatio } from "./support/contrast";

const css = readFileSync(resolve(process.cwd(), "src/style.css"), "utf8");

// Every text token against every background it is drawn on.
const TEXT = ["chalk", "muted", "failing", "stale", "amber"];
const BACKGROUNDS = ["ground", "panel"];

describe("contrast", () => {
  const t = colourTokens(css);
  it("defines every token used", () => {
    for (const name of [...TEXT, ...BACKGROUNDS]) expect(t[name], name).toBeDefined();
  });
  for (const fg of TEXT) {
    for (const bg of BACKGROUNDS) {
      it(`[8.4:AC-1] ${fg} on ${bg} meets AA (4.5:1)`, () => {
        expect(contrastRatio(t[fg], t[bg])).toBeGreaterThanOrEqual(AA_NORMAL_TEXT);
      });
    }
  }
});
