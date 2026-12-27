// Trends data shaping (docs/plans/FOOD_TRACKER_PLAN.md F2; option A,
// mocks/food-tracker/trends-graphs): the year the Trends tab reads at once, the chips that ease its
// window, and the per-day series the band charts draw. Pure, so the tests hold it.

import { type Summary, type Window, summarize } from "./bands";
import { localDate } from "./format";
import type { TrendDay, WeightEntry } from "./types";

/** One read covers every span: the chips and a pinch move a window over it, never re-fetch. */
export const TREND_DAYS = 365;

export const SPANS = [
  { label: "1W", days: 7 },
  { label: "1M", days: 30 },
  { label: "3M", days: 91 },
  { label: "6M", days: 182 },
  { label: "1Y", days: 365 },
] as const;

export type Span = (typeof SPANS)[number];

/** One number a day from the span's rows, null where the day has none. */
export function dayValues(
  days: ReadonlyArray<TrendDay>,
  pick: (d: TrendDay) => number | null | undefined,
): Array<number | null> {
  return days.map((d) => {
    const v = pick(d);
    return v == null || !Number.isFinite(v) ? null : v;
  });
}

/** The values a window covers, to the nearest whole day at each edge. */
export function inWindow<T>(values: ReadonlyArray<T>, w: Window): T[] {
  return values.slice(Math.max(0, Math.round(w.a)), Math.round(w.b));
}

/** The first and last weeks of readings in a window, each the week running from the window's
 *  first reading or back from its last, so sparse weigh-ins still give a start and an end. */
export function edgeWeeks(
  values: ReadonlyArray<number | null>,
  w: Window,
): { first: Summary; last: Summary; days: number } | null {
  const a = Math.max(0, Math.round(w.a));
  const seen = inWindow(values, w)
    .map((v, k) => [a + k, v] as const)
    .filter((p): p is readonly [number, number] => p[1] !== null);
  const head = seen[0];
  const tail = seen.at(-1);
  if (!head || !tail) return null;
  const first = summarize(seen.filter(([i]) => i < head[0] + 7).map(([, v]) => v));
  const last = summarize(seen.filter(([i]) => i > tail[0] - 7).map(([, v]) => v));
  return first && last ? { first, last, days: tail[0] - head[0] } : null;
}

/** Each local day's weigh-in, the last of the day when there were several. */
export function weighInsByDay(weights: ReadonlyArray<WeightEntry>): Map<string, number> {
  const out = new Map<string, number>();
  const sorted = [...weights].sort((a, b) => a.measured_at.localeCompare(b.measured_at));
  for (const w of sorted) out.set(localDate(new Date(w.measured_at)), w.value);
  return out;
}

export function shortDate(date: string): string {
  return new Date(`${date}T12:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}
