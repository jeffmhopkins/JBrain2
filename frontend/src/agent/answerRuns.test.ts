import { describe, expect, it } from "vitest";
import { type Anchored, answerRuns } from "./answerRuns";

const id = (offset: number) => offset;
const at = (pos: number | undefined, item: string, order = 0): Anchored<string> => ({
  at: pos,
  order,
  item,
});

describe("answerRuns", () => {
  it("cuts the prose where each item's call ran", () => {
    const text = "one. two. three.";
    expect(answerRuns(text, [at(5, "A"), at(10, "B")], id)).toEqual([
      { kind: "text", base: 0, text: "one. " },
      { kind: "item", item: "A" },
      { kind: "text", base: 5, text: "two. " },
      { kind: "item", item: "B" },
      { kind: "text", base: 10, text: "three." },
    ]);
  });

  it("keeps items at one spot in call order, whatever order they arrive in", () => {
    const runs = answerRuns("ab", [at(1, "late", 2), at(1, "early", 1)], id);
    expect(runs.filter((r) => r.kind === "item").map((r) => r.kind === "item" && r.item)).toEqual([
      "early",
      "late",
    ]);
  });

  it("sets an item with no call, or one past the revealed prose, at the end", () => {
    const runs = answerRuns("shown", [at(undefined, "A"), at(99, "B")], id);
    expect(runs).toEqual([
      { kind: "text", base: 0, text: "shown" },
      { kind: "item", item: "A" },
      { kind: "item", item: "B" },
    ]);
  });

  it("puts an item called before any prose first, and drops blank slices", () => {
    expect(answerRuns("  \nhi", [at(0, "A"), at(3, "B")], id)).toEqual([
      { kind: "item", item: "A" },
      { kind: "item", item: "B" },
      { kind: "text", base: 3, text: "hi" },
    ]);
  });

  it("moves a cut to the safe spot the caller names", () => {
    const runs = answerRuns("| a |\n| b |\nafter", [at(2, "A")], () => 12);
    expect(runs[0]).toEqual({ kind: "text", base: 0, text: "| a |\n| b |\n" });
    expect(runs[1]).toEqual({ kind: "item", item: "A" });
  });
});
