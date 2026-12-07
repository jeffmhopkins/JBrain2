import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// jsdom lays nothing out, so this guards the rule itself: without it the scenario list (a
// flex child with overflow hidden) shrank to the space above the run bar and the screen
// couldn't scroll to the scenarios below (owner, 2026-12-07: "I can't scroll the drills").
const css = () => readFileSync("src/screens/drills.css", "utf8");

describe("drills.css", () => {
  it("keeps the screen's children from shrinking so the screen scrolls", () => {
    expect(css()).toMatch(/\.dr-screen > \*\s*\{\s*flex-shrink:\s*0;/);
  });

  it("ends the list flush with its run bar, beating .screen-body's padding", () => {
    expect(css()).toMatch(/\.screen-body\.dr-home\s*\{\s*padding-bottom:\s*0;/);
  });
});
