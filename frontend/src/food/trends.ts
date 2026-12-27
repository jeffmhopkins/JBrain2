// Trends arithmetic (docs/plans/FOOD_TRACKER_PLAN.md F2), pure so the tests can hold it. Today
// is still being eaten, so it never counts toward an average; it is drawn, faded.

import type { AveragePoint, TrendDay } from "./types";

export const SPANS = [
  { label: "1W", days: 7, words: "1 wk" },
  { label: "1M", days: 30, words: "1 mo" },
  { label: "6W", days: 42, words: "6 wks" },
  { label: "3M", days: 90, words: "3 mo" },
  { label: "1Y", days: 365, words: "1 yr" },
] as const;

export type Span = (typeof SPANS)[number];

/** Past this many days a bar per day is too thin to read, so each bar is a week's average. */
export const DAILY_BARS_MAX = 90;

function mean(values: number[]): number | null {
  return values.length ? values.reduce((s, v) => s + v, 0) / values.length : null;
}

/** The daily average over the finished days that have an estimate. */
export function kcalAverage(days: TrendDay[], today: string): number | null {
  return mean(days.filter((d) => d.date !== today && d.kcal !== null).map((d) => d.kcal as number));
}

/** The daily average of Health Connect's calories burned over the finished days that have one. */
export function burnedAverage(days: TrendDay[], today: string): number | null {
  return mean(
    days
      .filter((d) => d.date !== today && d.burned_kcal !== null)
      .map((d) => d.burned_kcal as number),
  );
}

/** The average minutes asleep over the nights on record. Today's counts: last night is over. */
export function sleepAverage(days: TrendDay[]): number | null {
  return mean(days.flatMap((d) => (d.asleep_min == null ? [] : [d.asleep_min])));
}

export function proteinAverage(days: TrendDay[], today: string): number | null {
  return mean(
    days.filter((d) => d.date !== today && d.protein_g !== null).map((d) => d.protein_g as number),
  );
}

export function daysLogged(days: TrendDay[]): number {
  return days.filter((d) => d.meals > 0).length;
}

/** The 7-day average's move across the span: last point less first, and the first's date. */
export function weightChange(avg: AveragePoint[]): { delta: number; since: string } | null {
  const first = avg[0];
  const last = avg.at(-1);
  if (!first || !last || first === last) return null;
  return { delta: Math.round((last.value - first.value) * 10) / 10, since: first.date };
}

export interface Week {
  /** Index of the week's first day in `days`. */
  start: number;
  length: number;
  /** Average of the week's finished days with an estimate; null when it has none. */
  avg: number | null;
  /** The same for calories burned. */
  burned: number | null;
  /** The week's average minutes asleep, over its nights on record. */
  slept: number | null;
}

/** The span cut into weeks that end on today, so the last week is the current one. */
export function weeks(days: TrendDay[], today: string): Week[] {
  const out: Week[] = [];
  for (let end = days.length; end > 0; end -= 7) {
    const start = Math.max(0, end - 7);
    const week = days.slice(start, end);
    out.unshift({
      start,
      length: end - start,
      avg: kcalAverage(week, today),
      burned: burnedAverage(week, today),
      slept: sleepAverage(week),
    });
  }
  return out;
}

export function shortDate(date: string): string {
  return new Date(`${date}T12:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}
