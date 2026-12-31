import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { applySpoken } from "./spoken";

// The phone keyboard's cases (`SpokenTest.kt` reads the same file): the two ports agree on each.
// Read from the frontend package, where its tests run.
const CASES = readFileSync("../android/app/src/test/resources/spoken_cases.tsv", "utf8")
  .split("\n")
  .filter((line) => line !== "" && !line.startsWith("#"))
  .map((line) => {
    const tab = line.indexOf("\t");
    const lines = (s: string) => s.replaceAll("\\n", "\n");
    return [lines(line.slice(0, tab)), lines(line.slice(tab + 1))] as const;
  });

describe("spoken punctuation, as the keyboard takes it", () => {
  it("reads the shared cases", () => {
    expect(CASES.length).toBeGreaterThan(20);
  });

  it.each(CASES)("%j becomes %j", (engine, typed) => {
    expect(applySpoken(engine)).toBe(typed);
  });
});
