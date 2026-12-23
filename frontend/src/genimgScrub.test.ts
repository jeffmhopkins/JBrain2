import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// jsdom lays nothing out, so these read the stylesheet for two layout breaks the owner hit.
const CSS = readFileSync("src/styles.css", "utf8");

function rule(selector: string): string {
  const at = CSS.indexOf(`${selector} {`);
  expect(at).toBeGreaterThan(-1);
  return CSS.slice(at, CSS.indexOf("}", at));
}

describe("edit card compare", () => {
  it("sticks the scrub bar to the chat's padding edge without adding the omnibox again", () => {
    // .fb-chat already pads by --dock-h and --status-room, and a sticky box stops at that
    // padding: offsetting by them too floated the bar over the picture while scrolling.
    const scrub = rule(".fb-shell .tv-genimg-scrub");
    const bottom = scrub.match(/\n\s*bottom:\s*([^;]+);/)?.[1] ?? "";
    expect(bottom).not.toMatch(/--dock-h|--status-room/);
  });

  it("zeroes the global button padding on the icon-only Compare / Edited toggle", () => {
    // 16px a side in a 32px button left the icon no width at all.
    expect(rule(".fb-shell .tv-genimg-seg button")).toMatch(/\n\s*padding:\s*0;/);
  });
});
