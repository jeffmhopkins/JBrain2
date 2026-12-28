import { describe, expect, it, vi } from "vitest";
import {
  convertWeight,
  dayTitle,
  favouriteOf,
  mealKcalWith,
  mealSub,
  mealTitle,
  previewKcal,
  shiftDate,
  shortClock,
  stepGrams,
  stepWeight,
  tzOffsetFor,
} from "./format";
import { item, lunch } from "./testMeals";
import type { Favourite } from "./types";

describe("food arithmetic", () => {
  it("steps grams by 5, and by 1 under 20 g", () => {
    expect(stepGrams(35, -1)).toBe(30);
    expect(stepGrams(25, -1)).toBe(20);
    expect(stepGrams(20, -1)).toBe(19);
    expect(stepGrams(19, 1)).toBe(20);
    expect(stepGrams(20, 1)).toBe(25);
    expect(stepGrams(1, -1)).toBe(1);
  });

  it("previews a line's kcal by its own density", () => {
    const almonds = item({ id: "a", name: "Almonds", grams: 35, kcal: 205 });
    expect(previewKcal(almonds, 25)).toBe(146);
    expect(previewKcal(almonds, 35)).toBe(205);
    expect(previewKcal({ ...almonds, grams: null }, 25)).toBe(205);
    expect(previewKcal({ ...almonds, kcal: null }, 25)).toBeNull();
  });

  it("totals the meal with one line changed", () => {
    const meal = lunch();
    const almonds = meal.items[1] as (typeof meal.items)[number];
    expect(mealKcalWith(meal, almonds, 146)).toBe(681);
  });

  it("steps and converts weight to one decimal", () => {
    expect(stepWeight(183.4, "lb", 1)).toBe(183.6);
    expect(stepWeight(183.4, "lb", -1)).toBe(183.2);
    expect(stepWeight(83.2, "kg", 1)).toBe(83.3);
    expect(convertWeight(180, "lb", "kg")).toBe(81.6);
    expect(convertWeight(81.6, "kg", "lb")).toBe(179.9);
  });

  it("names the meal from its first lines and says whose numbers they are", () => {
    const meal = lunch();
    expect(mealTitle(meal)).toBe("Sausage, sliced, almonds, grapes");
    expect(mealSub(meal)).toBe("28 g protein");
    const fixed = {
      ...meal,
      items: meal.items.map((i, n) => (n ? i : { ...i, source: "owner" as const })),
    };
    expect(mealSub(fixed)).toBe("fixed by you");
    expect(mealTitle({ ...meal, items: [], note_text: "2 eggs and toast" })).toBe(
      "2 eggs and toast",
    );
  });

  it("titles the day", () => {
    expect(dayTitle("2026-12-26", "2026-12-26")).toBe("Today");
    expect(dayTitle("2026-12-25", "2026-12-26")).toBe("Yesterday");
    expect(dayTitle("2026-12-23", "2026-12-26")).toBe("Wed, Dec 23");
    expect(shiftDate("2026-12-31", 1)).toBe("2027-01-01");
    expect(shiftDate("2026-03-01", -1)).toBe("2026-02-28");
  });

  it("reads a day's UTC offset at its own local noon, not today's", () => {
    // A zone 4 h behind UTC in summer and 5 h in winter, whatever the machine's own zone.
    const seen: number[] = [];
    const spy = vi.spyOn(Date.prototype, "getTimezoneOffset").mockImplementation(function (
      this: Date,
    ) {
      seen.push(this.getHours());
      return this.getMonth() >= 3 && this.getMonth() <= 9 ? 240 : 300;
    });
    try {
      expect(tzOffsetFor("2026-07-01")).toBe(-240);
      expect(tzOffsetFor("2026-01-15")).toBe(-300);
      expect(seen).toEqual([12, 12]);
    } finally {
      spy.mockRestore();
    }
  });

  it("writes the Today page's short clock", () => {
    expect(shortClock("11:17")).toBe("11:17a");
    expect(shortClock("18:00")).toBe("6p");
    expect(shortClock("00:05")).toBe("12:05a");
    expect(shortClock("12:00")).toBe("12p");
  });
});

describe("favouriteOf", () => {
  const latte: Favourite = {
    id: "fav-latte",
    name: "Morning latte",
    kcal: 125,
    times_used: 3,
    last_used_at: null,
    items: [
      { position: 0, name: "Latte", grams: 240, kcal: 120, protein_g: 6, carbs_g: 9, fat_g: 6 },
      { position: 1, name: "Sugar", grams: 2, kcal: 5, protein_g: 0, carbs_g: 1, fat_g: 0 },
    ],
  };
  const lines = [
    item({ id: "a", name: "latte ", position: 0, kcal: 120.4 }),
    item({ id: "b", name: "Sugar", position: 1, kcal: 5 }),
  ];

  it("names the favorite the meal was logged from", () => {
    const meal = lunch({ favourite: true, favourite_id: "fav-latte" });
    expect(favouriteOf(meal, [latte])).toEqual({ name: "Morning latte", from: true });
  });

  it("is still a favorite, unnamed, before the list is loaded", () => {
    expect(favouriteOf(lunch({ favourite: true, favourite_id: "x" }), [])).toEqual({
      name: null,
      from: true,
    });
  });

  it("matches a logged meal's lines to a favorite, name for name and kcal for kcal", () => {
    expect(favouriteOf(lunch({ items: lines }), [latte])).toEqual({
      name: "Morning latte",
      from: false,
    });
    // A meal still waiting for review is never a favorite, whatever it holds.
    expect(favouriteOf(lunch({ items: lines, approved_at: null }), [latte])).toBeNull();
    const more = [...lines, item({ id: "c", name: "Muffin", position: 2 })];
    expect(favouriteOf(lunch({ items: more }), [latte])).toBeNull();
    const bigger = [lines[0], item({ id: "b", name: "Sugar", position: 1, kcal: 20 })];
    expect(favouriteOf(lunch({ items: bigger as never }), [latte])).toBeNull();
    expect(favouriteOf(lunch({ items: [] }), [latte])).toBeNull();
  });
});
