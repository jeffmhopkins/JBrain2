import { readFileSync, readdirSync } from "node:fs";
import ts from "typescript";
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
// and iOS draws these text-default symbols in colour too unless a VS15 (U+FE0E, or its
// `\uFE0E` escape in a string) follows.
const EMOJI =
  /\p{Emoji_Presentation}|\uFE0F|[\u26A0\u23F8\u23EF\u23F9\u23FA\u2600\u270F\u2764\u25B6\u25C0](?!\uFE0E|\\uFE0E)/u;

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = `${dir}/${entry.name}`;
    if (entry.isDirectory()) return sources(path);
    return /\.(tsx?|css)$/.test(entry.name) && !/\.test\./.test(entry.name) ? [path] : [];
  });
}

/** The file with its comments blanked (lines kept), so prose about a glyph is not a glyph
 *  shown. TypeScript's parser finds them: a regex took `accept="image/*"` for a comment's
 *  start and hid the code after it. CSS has only block comments and no `/*` inside strings. */
function code(text: string, path: string): string {
  const blank = (c: string) => c.replace(/[^\n]/g, " ");
  if (path.endsWith(".css")) return text.replace(/\/\*[\s\S]*?\*\//g, blank);
  const kind = path.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, kind);
  const spans = new Map<number, number>();
  const note = (ranges: ts.CommentRange[] | undefined) => {
    for (const r of ranges ?? []) spans.set(r.pos, r.end);
  };
  // Every token is a child somewhere, so the comments before and after each one are all of them.
  const walk = (node: ts.Node) => {
    note(ts.getLeadingCommentRanges(text, node.getFullStart()));
    note(ts.getTrailingCommentRanges(text, node.getEnd()));
    for (const child of node.getChildren(file)) walk(child);
  };
  walk(file);
  let out = text;
  for (const [pos, end] of spans)
    out = out.slice(0, pos) + blank(out.slice(pos, end)) + out.slice(end);
  return out;
}

function hitsIn(text: string, path: string): string[] {
  // Most files hold no candidate at all; parsing every one of them ran past the test timeout on CI.
  if (!EMOJI.test(text)) return [];
  return code(text, path)
    .split("\n")
    .flatMap((line, i) => {
      const m = line.match(EMOJI);
      return m ? [`${path}:${i + 1} ${m[0]}`] : [];
    });
}

describe("no emoji icons in the app's own UI", () => {
  it("finds none in source outside the allowed files", () => {
    const hits = sources("src")
      .filter((path) => !ALLOWED.has(path))
      .flatMap((path) => hitsIn(readFileSync(path, "utf8"), path));
    expect(hits).toEqual([]);
  });

  it("catches an emoji in code and skips one in a comment", () => {
    expect(hitsIn('<span aria-hidden="true">📌</span> Keep', "a.tsx")).toHaveLength(1);
    expect(hitsIn("// a 📌 in a comment\nconst a = 1;", "a.ts")).toEqual([]);
    expect(hitsIn('const s = "a // 📌";', "a.ts")).toHaveLength(1);
    expect(hitsIn('<input accept="image/*" />\n<b>📌</b>\n{/* x */}', "a.tsx")).toHaveLength(1);
    expect(hitsIn("/* 📌 */ .a { content: '📌'; }", "a.css")).toHaveLength(1);
    expect(hitsIn('const t = "☆ ◇ ✎ ✓ ✕ ▶\uFE0E";', "a.ts")).toEqual([]);
    expect(hitsIn('const t = "▶\\uFE0E";', "a.ts")).toEqual([]);
    expect(hitsIn('const t = "▶";', "a.ts")).toHaveLength(1);
  });
});
