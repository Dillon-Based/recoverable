/**
 * Lookups by role and accessible name, the way a user or screen reader finds things.
 * The dashboard has no Testing Library, so these cover the few landmarks `src/render.ts`
 * labels: a markup refactor that keeps the semantics keeps these tests green.
 */

type Root = ParentNode;

function one<T extends Element>(root: Root, selector: string, what: string): T {
  const found = root.querySelector<T>(selector);
  if (!found) throw new Error(`no ${what} (${selector})`);
  return found;
}

/** A labelled region: `<section aria-label>` or `role="region"`. */
export function region(root: Root, name: string): HTMLElement {
  return one(root, `section[aria-label="${name}"], [role="region"][aria-label="${name}"]`, `region "${name}"`);
}

/** The rail: the navigation labelled Views. */
export function views(root: Root): HTMLElement {
  return one(root, 'nav[aria-label="Views"]', "navigation Views");
}

/** The aside labelled Detail. */
export function detail(root: Root): HTMLElement {
  return one(root, 'aside[aria-label="Detail"]', "complementary Detail");
}

/** A `role="group"` element by its label. */
export function group(root: Root, name: string): HTMLElement {
  return one(root, `[role="group"][aria-label="${name}"]`, `group "${name}"`);
}

/** The button whose text is exactly `name`. */
export function button(root: Root, name: string): HTMLButtonElement {
  const found = [...root.querySelectorAll<HTMLButtonElement>("button")].filter((b) => b.textContent === name);
  if (found.length !== 1) throw new Error(`${found.length} buttons named "${name}"`);
  return found[0];
}

/** The rail entry marked `aria-current="page"`. */
export function currentView(root: Root): string | null | undefined {
  return views(root).querySelector('[aria-current="page"]')?.textContent;
}

/** Every element with `role="alert"`. */
export function alerts(root: Root): Element[] {
  return [...root.querySelectorAll('[role="alert"]')];
}

/** The `role="img"` element whose label starts with `name`, or null. */
export function image(root: Root, name: string): HTMLElement | null {
  return [...root.querySelectorAll<HTMLElement>('[role="img"]')].find((n) =>
    n.getAttribute("aria-label")?.startsWith(name),
  ) ?? null;
}
