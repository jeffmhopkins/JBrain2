import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// jsdom lays nothing out, so this reads the stylesheet for the break the owner hit.
const CSS = readFileSync("src/styles.css", "utf8");

function rules(selector: string): string[] {
  const out: string[] = [];
  for (let at = CSS.indexOf(selector); at > -1; at = CSS.indexOf(selector, at + 1)) {
    const open = CSS.indexOf("{", at);
    // The selector itself, not a longer class it begins (`.sheet` in `.sheet-scrim`).
    if (/^\s*$/.test(CSS.slice(at + selector.length, open)) && /[\s,}]/.test(CSS[at - 1] ?? "\n")) {
      out.push(CSS.slice(open, CSS.indexOf("}", open)));
    }
  }
  return out;
}

describe("Context sheet scrolling", () => {
  it("lets a swipe on a row list carry on to the sheet", () => {
    // Chrome honors `overscroll-behavior: contain` even on a list too short to scroll, so a
    // swipe on the Disk cache tab's prompt lists, most of the tab, never moved the sheet.
    const lists = rules(".ctxs-list");
    expect(lists.length).toBeGreaterThan(0);
    for (const body of lists) expect(body).not.toMatch(/overscroll-behavior/);
  });

  it("keeps the sheet itself the scroller", () => {
    const [sheet] = rules(".sheet");
    expect(sheet).toMatch(/\n\s*overflow-y:\s*auto;/);
  });
});
