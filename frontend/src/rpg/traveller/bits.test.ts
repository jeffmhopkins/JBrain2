import { describe, expect, it } from "vitest";
import { storyLine } from "./bits";

describe("storyLine", () => {
  it("says what was chosen, from what, and why", () => {
    expect(
      storyLine({ what: "chose", entry: "Ship's Boat or two Ship Shares", option: 1, term: 3 }),
    ).toBe(`Chose two Ship Shares, from "Ship's Boat or two Ship Shares".`);
    expect(storyLine({ what: "chose", entry: "Pilot", option: 0, speciality: "spacecraft" })).toBe(
      "Chose Pilot (spacecraft).",
    );
    expect(
      storyLine({ what: "gained", entry: "Melee (blade) 1", source: "Navy rank 1 bonus" }),
    ).toBe("Gained Melee (blade) 1 (from Navy rank 1 bonus).");
    expect(storyLine({ what: "adjusted", kind: "enemy", args: {}, why: "Navy mishap 4" })).toBe(
      "Gained an Enemy (from Navy mishap 4).",
    );
    expect(storyLine({ what: "characteristics rolled", totals: [8, 5, 12] })).toBe(
      "Rolled characteristics: 8, 5, 12.",
    );
    expect(storyLine({ what: "item chosen", benefit: "Weapon", item: "Autopistol" })).toBe(
      "Weapon benefit: took Autopistol.",
    );
  });
});

describe("storyLine options", () => {
  it("reads an option as the engine splits it", () => {
    expect(
      storyLine({ what: "chose", entry: "Gain Admin 1, Pilot 1 or Gambler 1", option: 1 }),
    ).toBe(`Chose Pilot 1, from "Gain Admin 1, Pilot 1 or Gambler 1".`);
    expect(
      storyLine({ what: "chose", entry: "Pilot (small craft or spacecraft)", option: 0 }),
    ).toBe("Chose Pilot (small craft or spacecraft).");
    expect(storyLine({ what: "cash", result: "Cr5000" })).toBe("Mustering-out cash: Cr5000.");
  });
});
