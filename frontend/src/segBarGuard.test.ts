import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Every tab bar and pick-one row is the one segmented bar (DESIGN.md "Segmented control",
// "Pick-one control"; owner 2026-12-23: "we have quite a few of these tab radio button type
// things around. Standardize it to the correct one"). About forty home-made variants had grown
// before this guard: pills in a track, underlines, inset rings. It reads the source, since jsdom
// lays nothing out, and fails when a new one starts.

function files(dir: string, ext: RegExp): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const path = `${dir}/${e.name}`;
    if (e.isDirectory()) return files(path, ext);
    return ext.test(e.name) && !/\.test\./.test(e.name) ? [path] : [];
  });
}

const TSX = files("src", /\.tsx$/).map((path) => ({ path, src: readFileSync(path, "utf8") }));
const CSS = files("src", /\.css$/).map((path) => ({ path, src: readFileSync(path, "utf8") }));

/** Strips which the owner picked as their own drawing, each from a binding mock. */
const OWN_TABLISTS = new Set([
  // Tasks' group filter chips, the owner's pick B of docs/mocks/task-grouping/.
  "task-chiprow",
  // The widget library's topic chips, the same chips, Library B of docs/mocks/widgets/library.html.
  "wl-chips",
]);

/** The tabs inside those strips. */
const OWN_TABS = new Set(["task-chip"]);

/** Bespoke pick rows kept because each option draws what it picks. */
const OWN_PICKS = new Set([
  // Each night colour is drawn in itself on black, as the wall panel shows it.
  "jp-set-seg",
  // Icon-only Compare / Edited, sharing its row with the edit's caption in a chat card.
  "tv-genimg-seg",
]);

function openingTags(src: string, attr: RegExp): string[] {
  return [...src.matchAll(/<[a-zA-Z][^<>]*?>/gs)].map((m) => m[0]).filter((t) => attr.test(t));
}

function classTokens(tag: string): string[] {
  const m = tag.match(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{"([^"]*)"\})/);
  return (m?.[1] ?? m?.[2] ?? m?.[3] ?? "").replace(/\$\{[^}]*\}/g, " ").split(/\s+/);
}

describe("one segmented bar", () => {
  it("draws every tab bar as a .seg-row", () => {
    const off = TSX.flatMap(({ path, src }) =>
      openingTags(src, /role="tablist"/)
        .filter((t) => {
          const cls = classTokens(t);
          return !cls.includes("seg-row") && !cls.some((c) => OWN_TABLISTS.has(c));
        })
        .map((t) => `${path}: ${t.slice(0, 90)}`),
    );
    expect(off).toEqual([]);
  });

  it("draws every tab as a .seg", () => {
    const off = TSX.flatMap(({ path, src }) =>
      openingTags(src, /role="tab"(?!list|panel)/)
        .filter((t) => {
          const cls = classTokens(t);
          return !cls.includes("seg") && !cls.some((c) => OWN_TABS.has(c));
        })
        .map((t) => `${path}: ${t.slice(0, 90)}`),
    );
    expect(off).toEqual([]);
  });

  it("styles no picked state of a home-made bar", () => {
    const picked =
      /(?:^|[}\s,])((?:\.[\w-]+\s+)*\.[\w-]*(?:seg|segs|tabs?|steps|picker)\b[^{,]*?(?:\.on\b|\.active\b|\[aria-(?:pressed|selected|checked)="true"\]))/gm;
    const off = CSS.flatMap(({ path, src }) =>
      [...src.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(picked)]
        .map((m) => (m[1] ?? "").trim())
        .filter((sel) => ![...OWN_PICKS].some((own) => sel.includes(own)))
        .map((sel) => `${path}: ${sel}`),
    );
    expect(off).toEqual([]);
  });
});
