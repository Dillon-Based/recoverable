import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { AA_NORMAL_TEXT, colourTokens, contrastRatio } from "./support/contrast";

const css = readFileSync(resolve(process.cwd(), "src/style.css"), "utf8");
const block = (selector: string) => css.slice(css.indexOf(`${selector} {`), css.indexOf("}", css.indexOf(`${selector} {`)));

const light = colourTokens(block(":root"));
// The dark block overrides; a token it leaves alone keeps its light value.
const THEMES = { light, dark: { ...light, ...colourTokens(block(':root[data-theme="dark"]')) } };

// Every text token against every background it is drawn on.
const PAIRS: [string, string][] = [
  ...["fg", "muted", "accent", "failing", "stale"].flatMap((fg): [string, string][] => [
    [fg, "bg"],
    [fg, "panel"],
  ]),
  ["on-lacquer", "lacquer"],
  ["on-lacquer-gold", "lacquer"],
];

describe.each(Object.entries(THEMES))("contrast, %s theme", (_, tokens) => {
  it.each(PAIRS)("[8.4:AC-1] %s on %s meets AA (4.5:1)", (fg, bg) => {
    expect(tokens[fg], fg).toBeDefined();
    expect(tokens[bg], bg).toBeDefined();
    expect(contrastRatio(tokens[fg], tokens[bg])).toBeGreaterThanOrEqual(AA_NORMAL_TEXT);
  });
});
