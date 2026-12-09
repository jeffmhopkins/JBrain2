import { describe, expect, it } from "vitest";
import { ATTRIBUTES } from "./CharacterView";
import { ACTION_INFO, attributeTopic, rollReading, rule, stakesReading } from "./rules";

describe("the rules' words", () => {
  it("explains every action the sheet shows, and lists each under its attribute", () => {
    const all = Object.values(ATTRIBUTES).flat();
    expect(Object.keys(ACTION_INFO).sort()).toEqual([...all].sort());
    for (const [attr, acts] of Object.entries(ATTRIBUTES)) {
      const r = rule(attributeTopic(attr));
      expect(r.list?.map(([t]) => t.toLowerCase())).toEqual(acts);
    }
  });

  it("falls back to the attributes overview for a name it doesn't know", () => {
    expect(attributeTopic("luck")).toBe("attributes");
  });

  it("reads an action roll: the highest die counts", () => {
    expect(rollReading({ roll: "action", dice: [2, 5, 3], kept: 5, outcome: "partial" })).toBe(
      "You rolled 3 dice (2, 5, 3) and the highest, 5, counts. A 5 is success with a cost: it works, but trouble comes with it.",
    );
    expect(rollReading({ roll: "action", dice: [6], kept: 6, outcome: "success" })).toBe(
      "You rolled one die: 6. A 6 is a success: it works.",
    );
    expect(rollReading({ roll: "action", dice: [6, 6], kept: 6, outcome: "critical" })).toMatch(
      /Two or more 6s make a critical/,
    );
  });

  it("reads a zero pool as two dice, the lower kept", () => {
    expect(rollReading({ roll: "action", dice: [6, 2], kept: 2, outcome: "bad", pool: 0 })).toBe(
      "With no dice in the pool you rolled two (6, 2) and kept the lower, 2. A 2 is a bad outcome: it goes wrong.",
    );
  });

  it("reads a resist as its stress cost, not its outcome word", () => {
    expect(rollReading({ roll: "resist", dice: [4, 1], kept: 4, outcome: "partial" })).toMatch(
      /costs 6 minus 4: 2 stress\.$/,
    );
    expect(rollReading({ roll: "resist", dice: [6, 6], kept: 6, outcome: "critical" })).toMatch(
      /cleared 1 stress/,
    );
  });

  it("reads vice and engagement rolls for what they decide", () => {
    expect(rollReading({ roll: "vice", dice: [3], kept: 3, outcome: "bad" })).toMatch(
      /clears that much stress/,
    );
    expect(rollReading({ roll: "engagement", dice: [5], kept: 5, outcome: "partial" })).toMatch(
      /4 or 5 risky/,
    );
  });

  it("says what a position and an effect mean, and nothing for neither", () => {
    expect(stakesReading("risky", "great")).toBe(
      "Risky: if it goes wrong, the worst is moderate harm or 2 ticks on a clock. Great effect: a success does more than you'd expect.",
    );
    expect(stakesReading("desperate")).toMatch(/marks xp/);
    expect(stakesReading()).toBe("");
  });

  it("reads a resist or an engagement with no pool and the lower die kept as a zero pool", () => {
    expect(rollReading({ roll: "resist", dice: [5, 2], kept: 2, outcome: "bad" })).toMatch(
      /^With no dice in the pool you rolled two \(5, 2\) and kept the lower, 2\. .*4 stress\.$/,
    );
    expect(rollReading({ roll: "engagement", dice: [6, 6], kept: 6, outcome: "critical" })).toMatch(
      /opens the job controlled/,
    );
    expect(rollReading({ roll: "resist", dice: [2, 5], kept: 5, outcome: "partial" })).toMatch(
      /^You rolled 2 dice/,
    );
  });
});
