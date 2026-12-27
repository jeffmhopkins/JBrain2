import { describe, expect, it } from "vitest";
import {
  burnedAverage,
  daysLogged,
  kcalAverage,
  proteinAverage,
  weeks,
  weightChange,
} from "./trends";
import type { TrendDay } from "./types";

function day(date: string, kcal: number | null, meals = kcal === null ? 0 : 3): TrendDay {
  return {
    date,
    kcal,
    meals,
    protein_g: kcal === null ? null : kcal / 20,
    carbs_g: null,
    fat_g: null,
    burned_kcal: null,
  };
}

const DAYS = [
  day("2026-12-17", 2000),
  day("2026-12-18", null),
  day("2026-12-19", 2400),
  day("2026-12-20", 1600),
  day("2026-12-21", 2200),
  day("2026-12-22", 1800),
  day("2026-12-23", null),
  day("2026-12-24", 3000),
  day("2026-12-25", 2600),
  day("2026-12-26", 500, 1),
];

describe("trends arithmetic", () => {
  it("averages finished days with an estimate, leaving today and unknown days out", () => {
    expect(kcalAverage(DAYS, "2026-12-26")).toBe(15600 / 7);
    expect(proteinAverage(DAYS, "2026-12-26")).toBe(780 / 7);
    expect(kcalAverage([day("2026-12-26", 900)], "2026-12-26")).toBeNull();
  });

  it("counts the days with any meal", () => {
    expect(daysLogged(DAYS)).toBe(8);
  });

  it("cuts weeks that end on today", () => {
    const w = weeks(DAYS, "2026-12-26");
    expect(w.map((x) => [x.start, x.length])).toEqual([
      [0, 3],
      [3, 7],
    ]);
    expect(w[0]?.avg).toBe(2200);
    expect(w[1]?.avg).toBe((1600 + 2200 + 1800 + 3000 + 2600) / 5);
  });

  it("averages calories burned the same way, today left out, and per week", () => {
    const burned = DAYS.map((d, i) => ({ ...d, burned_kcal: i === 1 ? null : 2000 + i * 100 }));
    expect(burnedAverage(burned, "2026-12-26")).toBe(
      (2000 + 2200 + 2300 + 2400 + 2500 + 2600 + 2700 + 2800) / 8,
    );
    expect(burnedAverage(DAYS, "2026-12-26")).toBeNull();
    const w = weeks(burned, "2026-12-26");
    expect(w[0]?.burned).toBe(2100);
    expect(w[1]?.burned).toBe((2300 + 2400 + 2500 + 2600 + 2700 + 2800) / 6);
  });

  it("moves the 7-day average from the span's first point to its last", () => {
    expect(
      weightChange([
        { date: "2026-11-15", value: 186.5 },
        { date: "2026-12-01", value: 185 },
        { date: "2026-12-26", value: 183.6 },
      ]),
    ).toEqual({ delta: -2.9, since: "2026-11-15" });
    expect(weightChange([{ date: "2026-12-26", value: 183.6 }])).toBeNull();
  });
});
