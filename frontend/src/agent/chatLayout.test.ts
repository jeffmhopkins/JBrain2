// jsdom computes no layout, so this guards the rule itself. Without it the chat's flex
// column shrank the question block (overflow: hidden, so a min-height of 0) to its 2px
// border on any thread taller than the screen, and the owner could not see the question.

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const CSS = readFileSync("src/styles.css", "utf8");

function rule(selector: string): string {
  const at = CSS.indexOf(`${selector} {`);
  expect(at, `${selector} is missing`).toBeGreaterThan(-1);
  return CSS.slice(at, CSS.indexOf("}", at));
}

describe("the chat transcript's layout", () => {
  it("scrolls instead of squeezing its turns", () => {
    expect(rule(".fb-shell .fb-chat")).toMatch(/overflow-y:\s*auto/);
    expect(rule(".fb-shell .fb-chat > *")).toMatch(/flex-shrink:\s*0/);
  });
});
