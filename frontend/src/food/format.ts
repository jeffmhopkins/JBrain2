// The JHealth screen's arithmetic and words, kept pure so the tests can hold them.

import type { Favourite, FoodItem, Meal, MealLabel, WeightUnit } from "./types";

const LABEL: Record<MealLabel, string> = {
  breakfast: "Breakfast",
  lunch: "Lunch",
  dinner: "Dinner",
  snack: "Snack",
};

export function mealLabel(label: MealLabel): string {
  return LABEL[label];
}

/** East of UTC in minutes, as the box reads a local day (negated getTimezoneOffset). */
export function tzOffsetMinutes(at: Date = new Date()): number {
  return -at.getTimezoneOffset();
}

/** The offset in force at local noon on a given day, which a DST change can make differ from
 *  today's. Approximate on a transition day itself, where the morning and evening differ. */
export function tzOffsetFor(date: string): number {
  return tzOffsetMinutes(parseDate(date));
}

/** The local calendar date as YYYY-MM-DD. */
export function localDate(at: Date = new Date()): string {
  const y = at.getFullYear();
  const m = String(at.getMonth() + 1).padStart(2, "0");
  const d = String(at.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function parseDate(date: string): Date {
  const [y, m, d] = date.split("-").map(Number);
  return new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1, 12);
}

export function shiftDate(date: string, days: number): string {
  const at = parseDate(date);
  at.setDate(at.getDate() + days);
  return localDate(at);
}

/** "Today", "Yesterday", else a short weekday date. */
export function dayTitle(date: string, today: string): string {
  if (date === today) return "Today";
  if (date === shiftDate(today, -1)) return "Yesterday";
  return parseDate(date).toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}

/** Whole local days from `from` to `to` (both YYYY-MM-DD); noon to noon, so a DST day counts as
 *  one. */
export function daysBetween(from: string, to: string): number {
  return Math.round((parseDate(to).getTime() - parseDate(from).getTime()) / 86_400_000);
}

/** How old a weigh-in is on the day shown: "yesterday", "3 days ago", "2 weeks ago" on today; on a
 *  past day, against that day ("the day before", "3 days before"), never against now. */
export function weighInAge(measuredAt: string, day: string, today: string): string {
  const n = daysBetween(localDate(new Date(measuredAt)), day);
  const past = day !== today;
  if (n <= 0) return past ? "that day" : "today";
  if (n === 1) return past ? "the day before" : "yesterday";
  const plural = (k: number, unit: string) => `${k} ${unit}${k === 1 ? "" : "s"}`;
  // Each unit takes over where it reads at least as much as the last one did: 7 weeks, then 2
  // months at 56 days; 12 months, then a year at 365. Rounded, so 730 days is 2 years.
  const span =
    n < 14
      ? plural(n, "day")
      : n < 56
        ? plural(Math.floor(n / 7), "week")
        : n < 365
          ? plural(Math.round(n / 30.44), "month")
          : plural(Math.round(n / 365.25), "year");
  return `${span} ${past ? "before" : "ago"}`;
}

/** Noon on a past local day: a weigh-in logged while looking back at it. */
export function noonOf(date: string): string {
  return parseDate(date).toISOString();
}

/** A time as a `datetime-local` value on this device's clock, to the minute. */
export function localInput(at: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}`;
}

export function clockTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}

/** A clock time the short way the Today page writes it: "11:17a", "6p". From "HH:MM". */
export function shortClock(hhmm: string): string {
  const [h = 0, m = 0] = hhmm.split(":").map(Number);
  const hour = h % 12 || 12;
  const half = h < 12 ? "a" : "p";
  return m === 0 ? `${hour}${half}` : `${hour}:${String(m).padStart(2, "0")}${half}`;
}

/** The local "HH:MM" of an ISO time, for `shortClock`. */
export function localHHMM(iso: string): string {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** Minutes as the house writes a duration: "7h 05m", or "45m" under an hour. */
export function minutesText(min: number): string {
  const m = Math.round(min);
  const h = Math.floor(m / 60);
  return h > 0 ? `${h}h ${String(m % 60).padStart(2, "0")}m` : `${m}m`;
}

export function kcalText(n: number | null): string {
  return n === null ? "–" : Math.round(n).toLocaleString("en-US");
}

/** The row's description: the first lines' names, as a sentence ("Steak, eggs, greens"). */
export function mealTitle(meal: Meal): string {
  const names = [...meal.items]
    .sort((a, b) => a.position - b.position)
    .slice(0, 3)
    .map((item, i) =>
      i === 0 ? item.name : item.name.charAt(0).toLowerCase() + item.name.slice(1),
    );
  if (names.length > 0) return names.join(", ");
  return meal.note_text?.trim() || mealLabel(meal.meal_label);
}

/** The row's second line: whose numbers these are, else the protein. */
export function mealSub(meal: Meal): string {
  if (meal.items.some((i) => i.source === "owner")) return "fixed by you";
  if (meal.items.length > 0 && meal.items.every((i) => i.source === "usual")) return "remembered";
  if (meal.protein_g !== null) return `${Math.round(meal.protein_g)} g protein`;
  return "";
}

/** One stepper tap: 5 g at a time, 1 g once the portion is small enough for 5 to be coarse. */
export function stepGrams(grams: number, dir: 1 | -1): number {
  const fine = dir > 0 ? grams < 20 : grams <= 20;
  return Math.max(1, grams + dir * (fine ? 1 : 5));
}

/** The line's calories at a new weight, by its own density; a line with no weight keeps its kcal. */
export function previewKcal(item: FoodItem, grams: number): number | null {
  if (item.kcal === null) return null;
  if (!item.grams) return item.kcal;
  return Math.round((item.kcal / item.grams) * grams);
}

/** The meal's total once one line changes to `lineKcal`. */
export function mealKcalWith(meal: Meal, item: FoodItem, lineKcal: number | null): number {
  const others = meal.items.reduce((s, i) => (i.id === item.id ? s : s + (i.kcal ?? 0)), 0);
  return Math.round(others + (lineKcal ?? 0));
}

export const WEIGHT_STEP: Record<WeightUnit, number> = { lb: 0.2, kg: 0.1 };
const LB_PER_KG = 2.20462262;

export function roundWeight(value: number): number {
  return Math.round(value * 10) / 10;
}

export function stepWeight(value: number, unit: WeightUnit, dir: 1 | -1): number {
  return roundWeight(Math.max(0, value + dir * WEIGHT_STEP[unit]));
}

export function convertWeight(value: number, from: WeightUnit, to: WeightUnit): number {
  if (from === to) return value;
  return roundWeight(from === "lb" ? value / LB_PER_KG : value * LB_PER_KG);
}

export function weightText(value: number): string {
  return value.toFixed(1);
}

/** The favorite a meal is. `from`: logged from it (the box's link), named once the list is
 *  loaded. Otherwise a logged meal whose lines match a favorite's name for name and kcal for kcal
 *  (the meal a favorite was made from, or the same food logged by hand) matches it. A meal still
 *  waiting for review is never a favorite. */
export function favouriteOf(
  meal: Meal,
  favourites: readonly Favourite[],
): { name: string | null; from: boolean } | null {
  const linked = meal.favourite_id ? favourites.find((f) => f.id === meal.favourite_id) : null;
  if (linked) return { name: linked.name, from: true };
  if (meal.favourite) return { name: null, from: true };
  if (meal.approved_at === null) return null;
  const lines = [...meal.items].sort((a, b) => a.position - b.position);
  if (lines.length === 0) return null;
  const same = favourites.find(
    (f) =>
      f.items.length === lines.length &&
      [...f.items]
        .sort((a, b) => a.position - b.position)
        .every(
          (it, i) =>
            it.name.trim().toLowerCase() === lines[i]?.name.trim().toLowerCase() &&
            Math.abs(it.kcal - (lines[i]?.kcal ?? Number.NaN)) < 1,
        ),
  );
  return same ? { name: same.name, from: false } : null;
}
