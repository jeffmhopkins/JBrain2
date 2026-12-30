import { describe, expect, it } from "vitest";
import { windowStart } from "./tailWindow";

describe("windowStart", () => {
  it("holds the start still until the text outgrows the window", () => {
    const text = "a".repeat(7000);
    expect(windowStart(text, 0)).toBe(0);
  });

  it("moves the start to a line break about a window back", () => {
    const text = `${"a".repeat(4000)}\n${"b".repeat(5000)}`;
    const start = windowStart(text, 0);
    expect(start).toBe(4001);
    expect(windowStart(`${text}more`, start)).toBe(start); // and leaves it there
  });

  it("starts over when the text was replaced by a shorter one", () => {
    expect(windowStart("short", 4000)).toBe(0);
  });
});
