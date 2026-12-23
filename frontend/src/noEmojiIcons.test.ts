import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

// The app's marks are monochrome outline icons (DESIGN.md "Iconography"). An emoji in a
// button or label draws in the phone's own colours, and the owner caught a red 📌 on the
// viewer's Keep pill (2026-12-23) that read as foreign to everything around it. This guard
// reads the source, so a label that goes back to an emoji fails here rather than on the phone.
//
// It looks at code, not comments, and not at what jerv or a person writes: that text arrives
// at runtime and is theirs to style.

/** Files whose emoji are the point. The pet controller is a kids' toy whose big play
 *  buttons are emoji by design; speakable.ts maps emoji in jerv's text to words. */
const ALLOWED = new Set(["src/screens/ControlScreen.tsx", "src/agent/speakable.ts"]);

// Emoji_Presentation draws in colour everywhere; a variation selector 16 asks for colour;
// and iOS draws these few text-default symbols in colour too.
const EMOJI = /\p{Emoji_Presentation}|\uFE0F|[\u26A0\u23F8\u23EF\u23F9\u23FA\u2600\u270F\u2764]/u;

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = `${dir}/${entry.name}`;
    if (entry.isDirectory()) return sources(path);
    return /\.(tsx?|css)$/.test(entry.name) && !/\.test\./.test(entry.name) ? [path] : [];
  });
}

/** The file with its comments blanked, so prose about a glyph is not a glyph shown. */
function code(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, " "))
    .replace(/(^|[^:"'`])\/\/.*$/gm, "$1")
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, "");
}

describe("no emoji icons in the app's own UI", () => {
  it("finds none in source outside the allowed files", () => {
    const hits: string[] = [];
    for (const path of sources("src")) {
      if (ALLOWED.has(path)) continue;
      code(readFileSync(path, "utf8"))
        .split("\n")
        .forEach((line, i) => {
          const m = line.match(EMOJI);
          if (m) hits.push(`${path}:${i + 1} ${m[0]}`);
        });
    }
    expect(hits).toEqual([]);
  });

  it("catches a pin on a label", () => {
    expect(EMOJI.test(code('<span aria-hidden="true">📌</span> Keep'))).toBe(true);
    expect(EMOJI.test(code("// a 📌 in a comment"))).toBe(false);
    expect(EMOJI.test(code("☆ ◇ ✎ ✓ ✕"))).toBe(false);
  });
});
