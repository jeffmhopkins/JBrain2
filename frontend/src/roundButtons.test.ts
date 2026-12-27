import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

// The global `button` rule pads every button 10px 16px. A round icon button is a fixed box
// (width = height) with its glyph centered inside, and that padding squeezes the content box
// narrower than the glyph, which then spills right of the middle: the assistant camera's X and
// flip, then the food camera's, each found by the owner on the phone (owner, 2026-12-27:
// "again have icons that are not centered in the buttons"). So a round button's own rule must
// say its padding. Read from source: jsdom lays nothing out, so a rendered check would pass.

const strip = (css: string) => css.replace(/\/\*[\s\S]*?\*\//g, "");

function tsxFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const path = `${dir}/${e.name}`;
    if (e.isDirectory()) return tsxFiles(path);
    return e.name.endsWith(".tsx") && !e.name.includes(".test.") ? [path] : [];
  });
}

/** Every class a `<button>` is given as a literal (a template's static words included). */
function buttonClasses(): Set<string> {
  const found = new Set<string>();
  for (const file of tsxFiles("src")) {
    const src = readFileSync(file, "utf8");
    for (const m of src.matchAll(/<button\b/g)) {
      let tag = src.slice((m.index ?? 0) + 7, (m.index ?? 0) + 807);
      const end = tag.search(/\n\s*>|\/>/);
      if (end >= 0) tag = tag.slice(0, end);
      const cls = tag.match(/className=\{?\s*["`]([^"`]*)["`]/);
      if (!cls?.[1]) continue;
      for (const word of cls[1].replace(/\$\{[^}]*\}/g, " ").match(/[a-z][\w-]*/g) ?? []) {
        found.add(word);
      }
    }
  }
  return found;
}

/** Rules for a fixed, round box (border-radius 50%, width = height in px) with no padding. */
function unpaddedRounds(css: string, isButton: (cls: string) => boolean): string[] {
  const bad: string[] = [];
  for (const m of strip(css).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selector = (m[1] ?? "").trim();
    const body = m[2] ?? "";
    if (selector.includes("::") || !/border-radius:\s*50%/.test(body)) continue;
    const w = body.match(/(?<![-\w])width:\s*([\d.]+px)/)?.[1];
    const h = body.match(/(?<![-\w])height:\s*([\d.]+px)/)?.[1];
    if (!w || w !== h || /(?<![-\w])padding\s*:/.test(body)) continue;
    const buttons = selector.split(",").some((part) => {
      const last = part.trim().split(/\s+/).pop() ?? "";
      return (
        last.startsWith("button") ||
        [...last.matchAll(/\.([\w-]+)/g)].some((c) => isButton(c[1] ?? ""))
      );
    });
    if (buttons) bad.push(selector.replace(/\s+/g, " "));
  }
  return bad;
}

describe("round icon buttons", () => {
  it("each say their own padding, so the global one can't push the glyph off center", () => {
    const classes = buttonClasses();
    // The scan must be seeing buttons at all, or it would pass on nothing.
    expect(classes.has("assist-camera-btn")).toBe(true);
    const sheets = [
      "src/styles.css",
      ...readdirSync("src/styles", { withFileTypes: true }).map((f) => `src/styles/${f.name}`),
    ].filter((f) => f.endsWith(".css"));
    const bad = sheets.flatMap((f) =>
      unpaddedRounds(readFileSync(f, "utf8"), (c) => classes.has(c)),
    );
    expect(bad).toEqual([]);
  });

  it("catches an unpadded round button and passes a padded one", () => {
    const isButton = (c: string) => c === "x";
    expect(
      unpaddedRounds(".x { width: 44px; height: 44px; border-radius: 50%; }", isButton),
    ).toEqual([".x"]);
    expect(
      unpaddedRounds(".x { width: 44px; height: 44px; border-radius: 50%; padding: 0; }", isButton),
    ).toEqual([]);
    expect(
      unpaddedRounds(".dot { width: 8px; height: 8px; border-radius: 50%; }", isButton),
    ).toEqual([]);
    expect(
      unpaddedRounds(".x { width: 44px; height: 40px; border-radius: 50%; }", isButton),
    ).toEqual([]);
  });
});
