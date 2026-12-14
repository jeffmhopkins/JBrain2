/** A FULL-SCREEN LAYER FILLS THE SCREEN IN BOTH ORIENTATIONS.
 *
 * The launcher stays open beneath a card picked from it, so a card overlay that is a centered
 * phone-width column (`max-width: 430px; margin: 0 auto`) looks right in portrait and, turned
 * sideways, leaves the launcher's tiles showing on both sides of it. Code, Coder, Workflow's
 * Runs and Tasks all shipped that way (owner, 2026-12-14). jsdom computes no layout, so the
 * guard reads the stylesheets: a rule that pins itself over the whole viewport (`position:
 * fixed` + `inset: 0`) and paints a background is a full-screen layer, and it may not narrow
 * itself. A sheet or toast that wants a column narrows its own panel, never the layer.
 */

import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

function sheets(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = `${dir}/${entry.name}`;
    if (entry.isDirectory()) out.push(...sheets(path));
    else if (entry.name.endsWith(".css")) out.push(path);
  }
  return out.sort();
}

/** Top-level rules only (`selector { decls }` with no nested block), which is how every
 *  full-screen layer here is written; a rule inside an @media block is skipped. */
function rules(css: string): { selector: string; body: string }[] {
  const out: { selector: string; body: string }[] = [];
  const stripped = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const m of stripped.matchAll(/(?<=^|\})\s*([^{}@]+?)\s*\{([^{}]*)\}/g)) {
    out.push({ selector: (m[1] ?? "").trim(), body: m[2] ?? "" });
  }
  return out;
}

const FULL = /position:\s*fixed/;
const INSET0 = /(^|[\s;])inset:\s*0\s*;/;
const PAINTS = /background(-color)?:/;
const NARROWS = /max-width:\s*(?!none)[^;]+;/;

describe("full-screen layers", () => {
  it("never narrow to a centered column the launcher can show around", () => {
    const narrowed: string[] = [];
    for (const path of sheets("src")) {
      for (const { selector, body } of rules(readFileSync(path, "utf8"))) {
        if (FULL.test(body) && INSET0.test(body) && PAINTS.test(body) && NARROWS.test(body)) {
          narrowed.push(`${path}: ${selector}`);
        }
      }
    }
    expect(narrowed).toEqual([]);
  });

  it("finds the layers it guards (not a vacuous pass)", () => {
    const found = new Set<string>();
    for (const path of sheets("src")) {
      for (const { selector, body } of rules(readFileSync(path, "utf8"))) {
        if (FULL.test(body) && INSET0.test(body) && PAINTS.test(body)) found.add(selector);
      }
    }
    for (const layer of [".subscreen", ".coder-screen", ".runs-screen", ".jcode-screen", ".ted"]) {
      expect(found).toContain(layer);
    }
  });
});
