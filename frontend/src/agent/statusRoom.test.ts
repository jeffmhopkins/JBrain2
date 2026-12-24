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
