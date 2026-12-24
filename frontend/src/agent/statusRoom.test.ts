import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// jsdom lays nothing out, so the room rule is read from the stylesheet.
const CSS = readFileSync("src/styles.css", "utf8");

describe("status line room", () => {
  it("is reserved only while the status line is up", () => {
    // Reserved for good, it left an empty band over the box once the line faded.
    expect(CSS).not.toMatch(/:has\(> \.dock-float\) \{\s*--status-room/);
    expect(CSS).toMatch(/:has\(> \.dock-float\):has\(\.fb-status\) \{\s*--status-room/);
  });

  it("eases the chat's foot padding", () => {
    const at = CSS.indexOf(".fb-shell .fb-chat {");
    expect(CSS.slice(at, CSS.indexOf("}", at))).toMatch(/transition: padding-bottom/);
  });
});

describe("Thought / Worked strip", () => {
  it("opens its trace as far below the chip as the rule sits above it", () => {
    const at = CSS.indexOf(".fb-shell .fb-act-view > .fb-thinking-trace {");
    expect(at).toBeGreaterThan(-1);
    expect(CSS.slice(at, CSS.indexOf("}", at))).toMatch(/margin-top: calc\(6px/);
    const row = CSS.indexOf(".fb-shell .fb-activity {");
    expect(CSS.slice(row, CSS.indexOf("}", row))).toMatch(/padding-top: calc\(6px/);
  });
});
