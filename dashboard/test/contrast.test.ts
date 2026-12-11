import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "src/style.css"), "utf8");

function tokens(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of css.matchAll(/--([a-z]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) out[m[1]] = m[2];
  return out;
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// Every text token against every background it is drawn on.
const TEXT = ["chalk", "muted", "failing", "stale", "amber"];
const BACKGROUNDS = ["ground", "panel"];

describe("contrast", () => {
  const t = tokens();
  it("defines every token used", () => {
    for (const name of [...TEXT, ...BACKGROUNDS]) expect(t[name], name).toBeDefined();
  });
  for (const fg of TEXT) {
    for (const bg of BACKGROUNDS) {
      it(`[8.4:AC-1] ${fg} on ${bg} meets AA (4.5:1)`, () => {
        expect(ratio(t[fg], t[bg])).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
});
