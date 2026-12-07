import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// jsdom lays nothing out, so this guards the rule itself: without it the scenario list (a
// flex child with overflow hidden) shrank to the space above the run bar and the screen
// couldn't scroll to the scenarios below (owner, 2026-12-07: "I can't scroll the drills").
describe("drills.css", () => {
  it("keeps the screen's children from shrinking so the screen scrolls", () => {
    const css = readFileSync("src/screens/drills.css", "utf8");
    expect(css).toMatch(/\.dr-screen > \*\s*\{\s*flex-shrink:\s*0;/);
  });
});
