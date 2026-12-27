import { describe, expect, it } from "vitest";
import { dayValues, edgeWeeks, inWindow, weighInsByDay } from "./trends";
import type { TrendDay, WeightEntry } from "./types";

const day = (date: string, kcal: number | null): TrendDay => ({
  date,
  kcal,
  meals: 0,
  protein_g: null,
  carbs_g: null,
  fat_g: null,
  burned_kcal: null,
});

describe("trends shaping", () => {
  it("reads one number a day, null where there is none or it isn't a number", () => {
    const days = [day("2026-12-01", 2000), day("2026-12-02", null), day("2026-12-03", Number.NaN)];
    expect(dayValues(days, (d) => d.kcal)).toEqual([2000, null, null]);
  });

  it("takes a window's days to the nearest whole day", () => {
    expect(inWindow([0, 1, 2, 3, 4, 5], { a: 1.4, b: 3.6 })).toEqual([1, 2, 3]);
  });

  it("keeps each day's last weigh-in", () => {
    const w = (id: string, at: string, value: number): WeightEntry => ({
      id,
      note_id: id,
      measured_at: at,
      value,
      unit: "lb",
    });
    const byDay = weighInsByDay([
      w("b", "2026-12-01T20:00:00", 185),
      w("a", "2026-12-01T07:00:00", 184),
      w("c", "2026-12-02T07:00:00", 183),
    ]);
    expect(byDay.get("2026-12-01")).toBe(185);
    expect(byDay.get("2026-12-02")).toBe(183);
  });

  it("finds the first and last weeks of readings, however sparse", () => {
    const values = [null, 190, null, 189, null, null, null, null, null, 186, null, 185];
    const ends = edgeWeeks(values, { a: 0, b: 12 });
    expect(ends?.first.avg).toBe(189.5);
    expect(ends?.last.avg).toBe(185.5);
    expect(ends?.days).toBe(10);
    expect(edgeWeeks([null, null], { a: 0, b: 2 })).toBeNull();
  });
});
