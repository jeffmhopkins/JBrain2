import { describe, expect, it } from "vitest";
import {
  OUTCOME_TONE,
  OUTCOME_WORD,
  boardsFor,
  darkSquare,
  faceLabel,
  faceTone,
  gridCols,
  labelAt,
  wedge,
} from "./dice";

describe("boardsFor", () => {
  it("gives one board per die, each with a section per face", () => {
    expect(boardsFor(6, 3)).toEqual([
      { sections: 6, part: null },
      { sections: 6, part: null },
      { sections: 6, part: null },
    ]);
  });

  it("splits a d100 into a tens board then a ones board", () => {
    expect(boardsFor(100, 2)).toEqual([
      { sections: 10, part: "tens" },
      { sections: 10, part: "ones" },
    ]);
  });
});

describe("faceLabel", () => {
  it("pads tens and leaves everything else alone", () => {
    expect(faceLabel({ sections: 10, part: "tens" }, 0)).toBe("00");
    expect(faceLabel({ sections: 10, part: "tens" }, 70)).toBe("70");
    expect(faceLabel({ sections: 10, part: "ones" }, 7)).toBe("7");
    expect(faceLabel({ sections: 6, part: null }, 4)).toBe("4");
  });
});

describe("the checkerboard", () => {
  it("lays a d20 out 4 by 5 and anything else six wide", () => {
    expect(gridCols(20)).toBe(5);
    expect(gridCols(30)).toBe(6);
  });

  it("alternates shades along a row and down a column", () => {
    expect([0, 1, 2, 3, 4].map((i) => darkSquare(i, 5))).toEqual([false, true, false, true, false]);
    expect(darkSquare(5, 5)).toBe(true);
  });
});

describe("the wheel", () => {
  it("draws each section as a closed wedge starting at the top", () => {
    const d = wedge(0, 6);
    expect(d.startsWith("M118.00 84.00")).toBe(true);
    expect(d.endsWith("Z")).toBe(true);
  });

  it("puts a section's label inside its wedge", () => {
    const { x, y } = labelAt(0, 4);
    expect(x).toBeGreaterThan(118);
    expect(y).toBeLessThan(118);
  });
});

describe("outcomes", () => {
  it("names and colours every outcome as the contract does", () => {
    expect(OUTCOME_WORD.partial).toBe("Success, with a cost");
    expect(OUTCOME_TONE).toEqual({ critical: "ok", success: "ok", partial: "warn", bad: "bad" });
  });

  it("tones a d6 face by what it means", () => {
    expect([1, 3, 4, 5, 6].map(faceTone)).toEqual(["lo", "lo", "mid", "mid", "hi"]);
  });
});
