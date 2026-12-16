/**
 * WCAG 2.x contrast ratio between two `#rrggbb` colours.
 *
 * Relative luminance (https://www.w3.org/TR/WCAG22/#dfn-relative-luminance): each sRGB
 * channel is linearised with cutoff 0.04045, below which it is divided by 12.92, above
 * which ((c + 0.055) / 1.055) ^ 2.4; then L = 0.2126 R + 0.7152 G + 0.0722 B.
 * WCAG 2.0 printed the cutoff as 0.03928; no 8-bit channel value lies between the two.
 * Contrast ratio (https://www.w3.org/TR/WCAG22/#dfn-contrast-ratio): (L1 + 0.05) / (L2 + 0.05),
 * L1 the lighter. AA for normal text is 4.5:1.
 */

export const AA_NORMAL_TEXT = 4.5;

function linear(channel8: number): number {
  const c = channel8 / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => linear(parseInt(hex.slice(i, i + 2), 16)));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** `--name: #rrggbb;` custom properties in a stylesheet. */
export function colourTokens(css: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of css.matchAll(/--([a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) out[m[1]] = m[2];
  return out;
}
