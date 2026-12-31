// `npm run dev:mock` fixtures for JHealth (docs/plans/FOOD_TRACKER_PLAN.md F1): today
// with breakfast, a remembered latte and a lunch still being estimated (mock B's first frame),
// a fuller yesterday, and two weeks of weigh-ins. A photo taken in mock dev is estimated after a
// few polls as the sausage plate of mock A. `?food=empty` opens on an empty day and
// `?food=error` on a box that won't answer (`?food=trends-error`: only Trends fails). Kept out of mock.ts, which is long enough;
// `mockFood` answers a /api/food path or returns null. Calories burned (F3) are seeded for most
// days; `?health=ask` adds a phone bridge whose Health Connect is not yet granted (the one-time
// prompt), `?health=on` one already granted, `?health=partial` one holding calories but not the other types. Without it the page is a plain browser.
// F4: a meal taken or typed here waits for Approve and log, today carries one meal already
// waiting (Needs review), two favorites are saved, and the Log tab reads every day back.
// F5: a year of nights and resting heart rates is seeded, and the bridge reads them too.

import { localDate, shiftDate } from "../food/format";
import type {
  AveragePoint,
  BurnedDay,
  Favourite,
  FoodDay,
  FoodItem,
  FoodLog,
  FoodRefSource,
  FoodTrends,
  HeartDay,
  HeartLine,
  HeartSample,
  ItemPatch,
  LogDay,
  Meal,
  MealLabel,
  NewItem,
  NewWeight,
  Night,
  SleepSession,
  SleepStage,
  StageSpan,
  TrendDay,
  Typical,
  WeightEntry,
  WeightPatch,
} from "../food/types";
import { keepMockFoodPhoto } from "./mockMedia";

type Line = [name: string, grams: number, kcal: number, p: number, c: number, f: number];

const SAUSAGE: Line[] = [
  ["Sausage, sliced", 130, 430, 22, 4, 36],
  ["Almonds", 35, 205, 7, 7, 18],
  ["Grapes", 100, 70, 1, 18, 0],
  ["Cantaloupe", 100, 35, 1, 8, 0],
];

interface Usual {
  name: string;
  grams: number | null;
  kcal: number | null;
}

let meals: Meal[] = [];
let weights: WeightEntry[] = [];
let favourites: Favourite[] = [];
const usuals: Usual[] = [];
// Meal notes deleted this page load: their client_id is refused again, as the box does.
const deletedNotes = new Set<string>();
// Days before yesterday, for Trends: what a year of logging looks like, without seeding meals.
const history = new Map<string, { kcal: number; protein: number }>();
// Calories burned per local day, as the box holds them after the phone's syncs.
const burned = new Map<string, number>();
// Sleep sessions by Health Connect id, and resting heart rate per day (F5), the same way.
const sleeps = new Map<string, SleepSession>();
const heart = new Map<string, HeartDay>();
/** The box's cap on favorites (food/repo.py MAX_FAVOURITES). */
export const MAX_FAVOURITES = 200;
/** The mock's leftovers pass: half of the first line left, the rest eaten. */
function leftOver(meal: Meal): Meal {
  const items = meal.items.map((it, i) => {
    if (i !== 0) return { ...it, served_grams: null, served_kcal: null, left_share: null };
    const grams = it.served_grams ?? it.grams ?? 0;
    const kcal = it.served_kcal ?? it.kcal ?? 0;
    return {
      ...it,
      grams: grams / 2,
      kcal: kcal / 2,
      protein_g: (it.protein_g ?? 0) / 2,
      carbs_g: (it.carbs_g ?? 0) / 2,
      fat_g: (it.fat_g ?? 0) / 2,
      served_grams: grams,
      served_kcal: kcal,
      left_share: 0.5,
    };
  });
  return {
    ...meal,
    items,
    kcal: items.reduce((n, it) => n + (it.kcal ?? 0), 0),
    leftovers_status: "ready",
    leftovers_note: `About half the ${items[0]?.name ?? "plate"} left.`,
  };
}

/** The mock's adjust pass: the first line takes the correction's words and a tenth fewer kcal. */
function adjustedItems(meal: Meal): Meal["items"] {
  const said = meal.adjust_text ?? "";
  return meal.items.map((it, i) =>
    i === 0 ? { ...it, name: `${it.name} (${said})`, kcal: Math.round((it.kcal ?? 0) * 0.9) } : it,
  );
}

/** Its proposal, waiting for Approve (F9c): nothing on the meal changes yet. */
function adjusted(meal: Meal): Meal {
  const items = adjustedItems(meal);
  const sum = (k: "kcal" | "protein_g" | "carbs_g" | "fat_g") =>
    items.reduce((n, it) => n + (it[k] ?? 0), 0);
  return {
    ...meal,
    adjust_status: "proposed",
    adjust_note: `Changed the ${meal.items[0]?.name ?? "meal"}: about 10% fewer kcal.`,
    adjust_proposal: {
      items: items.map((it, i) => ({
        name: it.name,
        grams: it.grams ?? 0,
        kcal: it.kcal ?? 0,
        protein_g: it.protein_g ?? 0,
        carbs_g: it.carbs_g ?? 0,
        fat_g: it.fat_g ?? 0,
        change: i === 0 ? ("changed" as const) : ("same" as const),
      })),
      removed: [],
      kcal: sum("kcal"),
      protein_g: sum("protein_g"),
      carbs_g: sum("carbs_g"),
      fat_g: sum("fat_g"),
    },
  };
}

// GETs a meal answers as still estimating, so the sheet's poll is visible.
const pollsLeft = new Map<string, number>();
let seq = 0;
let seeded = false;

function scenario(): string {
  return new URLSearchParams(globalThis.location?.search ?? "").get("food") ?? "";
}

function at(dayOffset: number, h: number, m: number): string {
  const d = new Date();
  d.setDate(d.getDate() + dayOffset);
  d.setHours(h, m, 0, 0);
  return d.toISOString();
}

function items(mealId: string, lines: Line[], source: FoodItem["source"] = "model"): FoodItem[] {
  return lines.map(([name, grams, kcal, p, c, f], i) => ({
    id: `${mealId}-i${i}`,
    position: i,
    name,
    grams,
    kcal,
    protein_g: p,
    carbs_g: c,
    fat_g: f,
    source,
  }));
}

function sum(list: FoodItem[], key: "kcal" | "protein_g" | "carbs_g" | "fat_g"): number | null {
  if (list.length === 0) return null;
  return list.reduce((s, i) => s + (i[key] ?? 0), 0);
}

function withTotals(meal: Meal): Meal {
  return {
    ...meal,
    kcal: sum(meal.items, "kcal"),
    protein_g: sum(meal.items, "protein_g"),
    carbs_g: sum(meal.items, "carbs_g"),
    fat_g: sum(meal.items, "fat_g"),
  };
}

function meal(
  id: string,
  eatenAt: string,
  label: MealLabel,
  lines: Line[],
  over: Partial<Meal> = {},
  source: FoodItem["source"] = "model",
): Meal {
  return withTotals({
    id,
    note_id: `note-${id}`,
    eaten_at: eatenAt,
    meal_label: label,
    note_text: null,
    status: "ready",
    photo_attachment_id: `att-${id}`,
    kcal: null,
    protein_g: null,
    carbs_g: null,
    fat_g: null,
    items: items(id, lines, source),
    approved_at: eatenAt,
    ...over,
  });
}

/** A typed meal's mock count: one line per thing named, as the box's model would split it. */
function fromWords(text: string): Line[] {
  return text
    .split(/,| and | with /i)
    .map((w) => w.trim())
    .filter(Boolean)
    .slice(0, 6)
    .map((w): Line => [w.charAt(0).toUpperCase() + w.slice(1), 120, 180, 8, 18, 7]);
}

function favourite(id: string, name: string, lines: Line[], used: number): Favourite {
  const list = lines.map(([n, grams, kcal, p, c, f], i) => ({
    position: i,
    name: n,
    grams,
    kcal,
    protein_g: p,
    carbs_g: c,
    fat_g: f,
  }));
  return {
    id,
    name,
    kcal: list.reduce((t, i) => t + i.kcal, 0),
    times_used: used,
    last_used_at: used ? at(-1, 7, 30) : null,
    items: list,
  };
}

function seed(): void {
  seeded = true;
  if (scenario() === "empty") return;
  meals = [
    meal("m-breakfast", at(0, 7, 40), "breakfast", [
      ["Steak", 140, 330, 36, 0, 20],
      ["Eggs", 100, 200, 14, 1, 15],
      ["Greens", 90, 80, 2, 6, 6],
    ]),
    meal(
      "m-latte",
      at(0, 10, 15),
      "snack",
      [["Latte, 16 oz", 470, 190, 12, 18, 7]],
      { photo_attachment_id: null, note_text: "latte" },
      "usual",
    ),
    meal("m-lunch", at(0, 12, 29), "lunch", [], { status: "estimating", approved_at: null }),
    meal(
      "m-review",
      at(0, 15, 40),
      "snack",
      [
        ["Banana", 120, 105, 1, 27, 0],
        ["Peanut butter", 32, 190, 8, 6, 16],
      ],
      { photo_attachment_id: null, note_text: "banana and peanut butter", approved_at: null },
    ),
    meal("m-y-breakfast", at(-1, 8, 5), "breakfast", [
      ["Greek yogurt", 200, 190, 18, 8, 10],
      ["Granola", 45, 210, 5, 30, 8],
      ["Blueberries", 70, 40, 0, 10, 0],
    ]),
    meal("m-y-lunch", at(-1, 12, 50), "lunch", [
      ["Caesar salad", 260, 470, 16, 18, 38],
      ["Chicken breast", 120, 200, 37, 0, 4],
    ]),
    meal("m-y-dinner", at(-1, 19, 10), "dinner", [
      ["Pizza, pepperoni", 280, 820, 34, 90, 36],
      ["Side salad", 80, 60, 1, 5, 4],
    ]),
  ];
  pollsLeft.set("m-lunch", 3);
  favourites = [
    favourite(
      "fav-coffee",
      "Morning coffee",
      [
        ["Coffee", 350, 5, 0, 0, 0],
        ["2% milk", 40, 20, 1, 2, 1],
      ],
      24,
    ),
    favourite("fav-latte", "Latte, 16 oz", [["Latte, 16 oz", 470, 190, 12, 18, 7]], 9),
  ];
  const base = [185.0, 184.8, 184.9, 184.4, 184.6, 184.2, 184.0, 184.3, 183.8, 183.9, 183.6, 183.8];
  weights = base.map((value, i) => ({
    id: `w-${i}`,
    note_id: `note-w-${i}`,
    measured_at: at(i - base.length, 6, 50 + (i % 5)),
    value,
    unit: "lb",
  }));
  weights.push({
    id: "w-today",
    note_id: "note-w-today",
    measured_at: at(0, 6, 55),
    value: 183.4,
    unit: "lb",
  });
  seedHistory();
}

// A seeded walk, so every reload draws the same year.
function rng(seed: number): () => number {
  let x = seed;
  return () => {
    x = (x * 9301 + 49297) % 233280;
    return x / 233280;
  };
}

function seedHistory(): void {
  const r = rng(11);
  const today = localDate();
  for (let back = 400; back >= 2; back--) {
    const date = shiftDate(today, -back);
    const weekend = [0, 6].includes(new Date(`${date}T12:00`).getDay());
    const holiday = back >= 2 && back <= 5;
    if (r() < 0.07) continue;
    const kcal = Math.round(2050 + (r() - 0.5) * 900 + (weekend ? 250 : 0) + (holiday ? 800 : 0));
    history.set(date, { kcal, protein: Math.round(80 + r() * 40) });
  }
  const b = rng(23);
  for (let back = 400; back >= 0; back--) {
    if (b() < 0.05) continue;
    const date = shiftDate(today, -back);
    burned.set(date, back === 0 ? 1430 : Math.round(2350 + (b() - 0.5) * 700));
  }
  const z = rng(31);
  for (let back = 400; back >= 0; back--) {
    if (z() < 0.06) continue;
    const date = shiftDate(today, -back);
    const asleep = Math.round(410 + (z() - 0.5) * 120);
    const bed = new Date(
      `${shiftDate(date, -1)}T23:${String(Math.floor(z() * 50)).padStart(2, "0")}`,
    );
    sleeps.set(`hc-${date}`, mockNight(`hc-${date}`, date, bed, asleep, z));
    heart.set(date, {
      date,
      resting: Math.round(56 + (z() - 0.5) * 8),
      min: 48,
      avg: 71,
      max: 150,
    });
  }
  const w = rng(5);
  for (let back = 400; back >= 13; back--) {
    if (w() < 0.25) continue;
    const trend = 191.5 - (400 - back) * 0.0168;
    weights.push({
      id: `w-h${back}`,
      note_id: `note-w-h${back}`,
      measured_at: at(-back, 6, 45),
      value: Math.round((trend + (w() - 0.5) * 1.8) * 10) / 10,
      unit: "lb",
    });
  }
}

function trends(count: number, tz: number): FoodTrends {
  const today = localDate();
  const dates = Array.from({ length: count }, (_, i) => shiftDate(today, i - count + 1));
  const days: TrendDay[] = dates.map((date) => {
    const own = meals.filter((m) => m.approved_at && localDay(m.eaten_at, tz) === date);
    const ready = own.filter((m) => m.status === "ready");
    const past = history.get(date);
    const burnedKcal = burned.get(date) ?? null;
    if (own.length === 0 && past) {
      return {
        date,
        kcal: past.kcal,
        meals: 3,
        protein_g: past.protein,
        carbs_g: null,
        fat_g: null,
        burned_kcal: burnedKcal,
        asleep_min: night(date)?.asleep_min ?? null,
        deep_min: night(date)?.deep_min ?? null,
        light_min: night(date)?.light_min ?? null,
        rem_min: night(date)?.rem_min ?? null,
        awake_min: night(date)?.awake_min ?? null,
        resting_bpm: restingOn(date),
      };
    }
    const sum = (k: "kcal" | "protein_g" | "carbs_g" | "fat_g") =>
      ready.length ? ready.reduce((s, m) => s + (m[k] ?? 0), 0) : null;
    return {
      date,
      kcal: sum("kcal"),
      meals: own.length,
      protein_g: sum("protein_g"),
      carbs_g: sum("carbs_g"),
      fat_g: sum("fat_g"),
      burned_kcal: burnedKcal,
      asleep_min: night(date)?.asleep_min ?? null,
      deep_min: night(date)?.deep_min ?? null,
      light_min: night(date)?.light_min ?? null,
      rem_min: night(date)?.rem_min ?? null,
      awake_min: night(date)?.awake_min ?? null,
      resting_bpm: restingOn(date),
    };
  });
  const first = dates[0] ?? today;
  const sorted = [...weights].sort((a, b) => a.measured_at.localeCompare(b.measured_at));
  const avg: AveragePoint[] = [];
  for (const date of dates) {
    const from = shiftDate(date, -6);
    const week = sorted.filter((w) => {
      const d = localDay(w.measured_at, tz);
      return d >= from && d <= date;
    });
    if (week.length === 0) continue;
    const value = week.reduce((s, w) => s + w.value, 0) / week.length;
    avg.push({ date, value: Math.round(value * 10) / 10 });
  }
  return {
    days,
    weights: sorted.filter((w) => localDay(w.measured_at, tz) >= first),
    weight_avg7: avg,
    unit: sorted.at(-1)?.unit ?? "lb",
  };
}

/** A seeded night: `asleep` minutes in a light, deep, REM rhythm from `bed`, a short wake. */
function mockNight(
  id: string,
  date: string,
  bed: Date,
  asleep: number,
  r: () => number,
): SleepSession {
  const stages: StageSpan[] = [];
  const order: SleepStage[] = ["light", "deep", "light", "rem"];
  let t = bed.getTime();
  let left = asleep;
  for (let i = 0; left > 0; i++) {
    const stage = order[i % order.length] ?? "light";
    const span = Math.min(left, Math.round((stage === "deep" ? 50 : 40) + r() * 30));
    stages.push({
      start: new Date(t).toISOString(),
      end: new Date(t + span * 60_000).toISOString(),
      stage,
    });
    t += span * 60_000;
    left -= span;
    if (i === 5) {
      stages.push({
        start: new Date(t).toISOString(),
        end: new Date(t + 12 * 60_000).toISOString(),
        stage: "awake",
      });
      t += 12 * 60_000;
    }
  }
  return {
    id,
    night: date,
    start: bed.toISOString(),
    end: new Date(t).toISOString(),
    stages,
    source: "com.google.android.apps.fitness",
  };
}

const ASLEEP = new Set<SleepStage>(["sleeping", "light", "deep", "rem"]);
const AWAKE = new Set<SleepStage>(["awake", "out_of_bed", "awake_in_bed"]);

const mins = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 60_000);
const staged = (s: SleepSession) =>
  s.stages.some((st) => ASLEEP.has(st.stage) || AWAKE.has(st.stage));

/** The box's overlap rank (food/sleep.py `_rank`): a staged session counts as 5/4 as long, so
 *  it wins only when it spans at least 80% of a stage-less one. Integer, so a tie is exact. */
const rank = (s: SleepSession) => mins(s.start, s.end) * (staged(s) ? 5 : 4);

/** What the box's night_of makes of the sessions ending on `date`: of overlapping sessions the
 *  best-ranked is kept; the rest are summed. */
function night(date: string): Night | null {
  const ranked = [...sleeps.values()]
    .filter((s) => s.night === date)
    .sort(
      (a, b) =>
        rank(b) - rank(a) ||
        Number(staged(b)) - Number(staged(a)) ||
        Date.parse(b.end) - Date.parse(a.end),
    );
  const own: SleepSession[] = [];
  for (const s of ranked)
    if (
      own.every(
        (k) => Date.parse(s.end) <= Date.parse(k.start) || Date.parse(s.start) >= Date.parse(k.end),
      )
    )
      own.push(s);
  if (own.length === 0) return null;
  const by = (pick: (st: SleepStage) => boolean) =>
    own.reduce(
      (n, s) =>
        n +
        (!staged(s)
          ? pick("sleeping")
            ? mins(s.start, s.end)
            : 0
          : s.stages
              .filter((st) => pick(st.stage))
              .reduce((m, st) => m + mins(st.start, st.end), 0)),
      0,
    );
  const longest = [...own].sort((a, b) => mins(b.start, b.end) - mins(a.start, a.end))[0];
  return {
    night: date,
    start_at: longest?.start ?? "",
    end_at: longest?.end ?? "",
    asleep_min: by((st) => ASLEEP.has(st)),
    awake_min: by((st) => AWAKE.has(st)),
    light_min: by((st) => st === "light"),
    deep_min: by((st) => st === "deep"),
    rem_min: by((st) => st === "rem"),
    sessions: own.length,
    stages: longest?.stages ?? [],
    source: longest?.source ?? null,
  };
}

function restingOn(date: string): number | null {
  const r = heart.get(date)?.resting;
  return r === undefined ? null : Math.round(r);
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function localDay(iso: string, tz: number): string {
  return new Date(new Date(iso).getTime() + tz * 60_000).toISOString().slice(0, 10);
}

function labelFor(iso: string): MealLabel {
  const at = new Date(iso);
  const minute = at.getHours() * 60 + at.getMinutes();
  if (minute < 10 * 60 + 30) return "breakfast";
  if (minute < 15 * 60) return "lunch";
  if (minute >= 17 * 60 && minute < 21 * 60 + 30) return "dinner";
  return "snack";
}

/** The box's `food/typical.py`: the 7 days before `date`, eaten to `cutoff` (minutes, or the
 *  whole day) and burned scaled to it. */
function typicalOf(date: string, tz: number, cutoff: number | null) {
  const days = Array.from({ length: 7 }, (_, i) => shiftDate(date, i - 7));
  const range = (values: number[], scaled: boolean): Typical | null =>
    values.length
      ? {
          avg: Math.round((values.reduce((s, v) => s + v, 0) / values.length) * 10) / 10,
          lo: Math.min(...values),
          hi: Math.max(...values),
          days: values.length,
          scaled,
        }
      : null;
  const eaten = days
    .map((d) => meals.filter((m) => m.approved_at && localDay(m.eaten_at, tz) === d))
    .filter((list) => list.length > 0)
    .map((list) =>
      list
        .filter((m) => {
          const t = new Date(m.eaten_at);
          return cutoff === null || t.getHours() * 60 + t.getMinutes() <= cutoff;
        })
        .reduce((s, m) => s + (m.kcal ?? 0), 0),
    );
  const share = cutoff === null ? 1 : cutoff / 1440;
  const burnt = days.flatMap((d) => {
    const b = burned.get(d);
    return b === undefined ? [] : [b * share];
  });
  return { eaten: range(eaten, false), burned: range(burnt, cutoff !== null) };
}

function day(date: string, tz: number): FoodDay {
  const that = meals
    .filter((m) => localDay(m.eaten_at, tz) === date)
    .sort((a, b) => a.eaten_at.localeCompare(b.eaten_at));
  const own = that.filter((m) => m.approved_at);
  const total = (k: "kcal" | "protein_g" | "carbs_g" | "fat_g") =>
    own.reduce((s, m) => s + (m[k] ?? 0), 0);
  const upTo = weights
    .filter((w) => localDay(w.measured_at, tz) <= date)
    .sort((a, b) => a.measured_at.localeCompare(b.measured_at));
  const weighIn = upTo.filter((w) => localDay(w.measured_at, tz) === date).at(-1) ?? null;
  const week = upTo.slice(-7);
  const avg7 = week.length ? week.reduce((s, w) => s + w.value, 0) / week.length : null;
  const sorted = [...weights].sort((a, b) => a.measured_at.localeCompare(b.measured_at));
  return {
    date,
    meals: own,
    totals: {
      kcal: total("kcal"),
      protein_g: total("protein_g"),
      carbs_g: total("carbs_g"),
      fat_g: total("fat_g"),
    },
    weight: weighIn,
    weight_avg7: avg7 === null ? null : Math.round(avg7 * 10) / 10,
    kcal_avg28: scenario() === "empty" ? null : 2230,
    last_weight: sorted.at(-1) ?? null,
    weight_latest: sorted.filter((w) => localDate(new Date(w.measured_at)) <= date).at(-1) ?? null,
    burned_kcal: burned.get(date) ?? null,
    needs_review: that.filter((m) => !m.approved_at),
    sleep: night(date),
    resting_bpm: restingOn(date),
    heart_samples: nightHeart(night(date)),
    ...(() => {
      const now = new Date();
      const cutoff = date === localDate() ? now.getHours() * 60 + now.getMinutes() : null;
      const t = typicalOf(date, tz, cutoff);
      const before = Array.from({ length: 7 }, (_, i) => shiftDate(date, i - 7));
      const asleep = before.flatMap((d) => night(d)?.asleep_min ?? []);
      const resting = before.flatMap((d) => restingOn(d) ?? []);
      const mean = (v: number[]) =>
        v.length ? Math.round((v.reduce((s, x) => s + x, 0) / v.length) * 10) / 10 : null;
      return {
        typical_eaten: t.eaten,
        typical_burned: t.burned,
        typical_at:
          cutoff === null
            ? null
            : `${String(Math.floor(cutoff / 60)).padStart(2, "0")}:${String(cutoff % 60).padStart(2, "0")}`,
        asleep_avg7: mean(asleep),
        resting_avg7: mean(resting),
      };
    })(),
  };
}

/** A day by the minute: low through the night, a morning walk, an afternoon of stairs. */
function heartLine(date: string): HeartLine {
  const resting = restingOn(date);
  if (resting === null) {
    return { date, resting_bpm: null, min_bpm: null, avg_bpm: null, max_bpm: null, samples: [] };
  }
  const t0 = new Date(`${date}T00:00:00`).getTime();
  const end = date === localDate() ? Date.now() : t0 + 1440 * 60_000;
  const samples: HeartSample[] = [];
  for (let t = t0; t < end; t += 60_000) {
    const m = (t - t0) / 60_000;
    const asleep = m < 420 || m > 1380;
    const walk = m >= 480 && m < 515 ? 45 : 0;
    const stairs = m >= 900 && m < 960 ? 25 + 15 * Math.sin(m / 3) : 0;
    const jitter = Math.sin(m / 23) * 3 + Math.sin(m / 7) * 1.5;
    const base = asleep ? resting - 8 : resting + 12;
    samples.push({ at: new Date(t).toISOString(), bpm: Math.round(base + walk + stairs + jitter) });
  }
  const v = samples.map((s) => s.bpm);
  return {
    date,
    resting_bpm: resting,
    min_bpm: Math.min(...v),
    avg_bpm: Math.round(v.reduce((a, b) => a + b, 0) / v.length),
    max_bpm: Math.max(...v),
    samples,
  };
}

/** Five-minute heart rate over a mock night, by the stage each slice falls in. */
function nightHeart(n: Night | null): HeartSample[] {
  if (!n) return [];
  const BPM: Partial<Record<SleepStage, number>> = { deep: 50, light: 56, rem: 63, sleeping: 56 };
  const out: HeartSample[] = [];
  for (let t = Date.parse(n.start_at); t <= Date.parse(n.end_at); t += 5 * 60_000) {
    const st = n.stages.find((x) => Date.parse(x.start) <= t && t < Date.parse(x.end));
    const base = (st && BPM[st.stage]) ?? 68;
    out.push({ at: new Date(t).toISOString(), bpm: base + Math.round(Math.sin(t / 7e5) * 3) });
  }
  return out;
}

function log(before: string, count: number, tz: number, kinds: string[]): FoodLog {
  const first = shiftDate(before, -count);
  const inSpan = (iso: string) => {
    const d = localDay(iso, tz);
    return d >= first && d < before;
  };
  const byDay = new Map<string, LogDay>();
  const bucket = (date: string) => {
    let d = byDay.get(date);
    if (!d) {
      d = {
        date,
        meals: [],
        weights: [],
        burned_kcal: burned.get(date) ?? null,
        sleep: null,
        resting_bpm: restingOn(date),
      };
      byDay.set(date, d);
    }
    return d;
  };
  for (const m of meals) {
    if (!inSpan(m.eaten_at)) continue;
    const wanted = m.approved_at ? kinds.includes("meal") : kinds.includes("review");
    if (wanted) bucket(localDay(m.eaten_at, tz)).meals.push(m);
  }
  if (kinds.includes("weight")) {
    for (const w of weights)
      if (inSpan(w.measured_at)) bucket(localDay(w.measured_at, tz)).weights.push(w);
  }
  if (kinds.includes("sleep")) {
    for (const s of sleeps.values()) {
      if (s.night >= first && s.night < before) bucket(s.night).sleep = night(s.night);
    }
  }
  for (const d of byDay.values()) {
    d.meals.sort((a, b) => b.eaten_at.localeCompare(a.eaten_at));
    d.weights.sort((a, b) => b.measured_at.localeCompare(a.measured_at));
  }
  const older = [
    ...meals.map((m) => localDay(m.eaten_at, tz)),
    ...weights.map((w) => localDay(w.measured_at, tz)),
    ...(kinds.includes("sleep") ? [...sleeps.values()].map((s) => s.night) : []),
  ]
    .filter((d) => d < first)
    .sort()
    .at(-1);
  return {
    days: [...byDay.values()].sort((a, b) => b.date.localeCompare(a.date)),
    next_before: older ? shiftDate(older, 1) : null,
  };
}

function replace(next: Meal): Meal {
  const fixed = withTotals(next);
  meals = meals.map((m) => (m.id === fixed.id ? fixed : m));
  return fixed;
}

function findItem(id: string): { meal: Meal; item: FoodItem } | null {
  for (const m of meals) {
    const item = m.items.find((i) => i.id === id);
    if (item) return { meal: m, item };
  }
  return null;
}

// A mock estimate's account (F8b), one piece per poll.
const MOCK_ACCOUNT = [
  "The plate has two links of sausage and a fried egg. I'll check the sausage first.",
  "\n\n› Looked up “pork sausage” in the food tables: 4 matches\n\n",
  "The cooked pork sausage row fits: about 300 kcal per 100 g, and the links look like 45 g each.",
  "\n\n› Settled on 2 items, 1 based on the food tables\n\n",
];

function patchItem(item: FoodItem, patch: ItemPatch): FoodItem {
  const next: FoodItem = { ...item, source: "owner" };
  // Another food now: the table row the estimate used no longer describes it (as the box does).
  if (patch.name && patch.name.trim().toLowerCase() !== item.name.trim().toLowerCase()) {
    next.ref_source = null;
    next.ref_name = null;
  }
  if (patch.name) next.name = patch.name;
  if (patch.grams !== undefined && item.grams) {
    const k = patch.grams / item.grams;
    const scale = (v: number | null) => (v === null ? null : Math.round(v * k * 10) / 10);
    next.grams = patch.grams;
    next.kcal = item.kcal === null ? null : Math.round(item.kcal * k);
    next.protein_g = scale(item.protein_g);
    next.carbs_g = scale(item.carbs_g);
    next.fat_g = scale(item.fat_g);
  } else if (patch.grams !== undefined) {
    next.grams = patch.grams;
  }
  if (patch.kcal !== undefined) next.kcal = patch.kcal;
  return next;
}

// The food tables (F8a): a download walks downloading, importing, ready over a few polls.
const REF_INFO: Record<
  FoodRefSource["id"],
  Pick<FoodRefSource, "title" | "licence" | "size_bytes">
> = {
  usda: { title: "USDA FoodData Central", licence: "Public domain (CC0)", size_bytes: 465564421 },
  off: {
    title: "Open Food Facts",
    licence: "Open Database License (ODbL)",
    size_bytes: 1579102303,
  },
};
const refState: Record<FoodRefSource["id"], { state: FoodRefSource["state"]; polls: number }> = {
  usda: { state: "ready", polls: 0 },
  off: { state: "idle", polls: 0 },
};

function refSources(): FoodRefSource[] {
  return (["usda", "off"] as const).map((id) => {
    const s = refState[id];
    if (s.state === "downloading" || s.state === "importing") {
      s.polls += 1;
      if (s.polls === 3) s.state = "importing";
      if (s.polls >= 5) s.state = "ready";
    }
    const info = REF_INFO[id];
    const running = s.state === "downloading" || s.state === "importing";
    return {
      id,
      ...info,
      state: s.state,
      bytes_done: running ? Math.round((info.size_bytes * Math.min(s.polls, 2)) / 3) : 0,
      bytes_total: running ? info.size_bytes : 0,
      rows: s.state === "ready" ? (id === "usda" ? 1972114 : 3540289) : 0,
      release: s.state === "ready" ? (id === "usda" ? "Branded 2026-10" : "2026-12-27") : "",
      error: "",
      finished_at: s.state === "ready" ? "2026-12-27T13:00:00Z" : null,
    };
  });
}

export function mockFood(url: URL, method: string, init?: RequestInit): Response | null {
  const path = url.pathname;
  if (!path.startsWith("/api/food/")) return null;
  if (!seeded) seed();
  if (scenario() === "error") return json({ detail: "food log unreachable" }, 503);
  const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : null;

  if (path === "/api/food/refs" && method === "GET") return json(refSources());
  const ref = /^\/api\/food\/refs\/(usda|off)$/.exec(path);
  if (ref) {
    const id = ref[1] as FoodRefSource["id"];
    if (method === "POST") {
      refState[id] = { state: "downloading", polls: 0 };
      return json(refSources(), 202);
    }
    if (method === "DELETE") {
      refState[id] = { state: "idle", polls: 0 };
      return new Response(null, { status: 204 });
    }
  }

  // The mock has no worker writing an account live: the sheet polls, as with a box that has no
  // feed.
  if (/^\/api\/food\/meals\/[^/]+\/live$/.test(path) && method === "GET") {
    return new Response('data: {"type":"unavailable"}\n\n', {
      headers: { "Content-Type": "text/event-stream" },
    });
  }

  if (path === "/api/food/heart/day" && method === "GET") {
    return json(heartLine(url.searchParams.get("date") ?? ""));
  }

  if (path === "/api/food/day" && method === "GET") {
    const date = url.searchParams.get("date") ?? "";
    return json(day(date, Number(url.searchParams.get("tz_offset_minutes") ?? 0)));
  }

  if (path === "/api/food/trends" && method === "GET") {
    if (scenario() === "trends-error") return json({ detail: "trends unreachable" }, 503);
    const count = Number(url.searchParams.get("days") ?? 42);
    return json(trends(count, Number(url.searchParams.get("tz_offset_minutes") ?? 0)));
  }

  if (path === "/api/food/meals" && method === "POST") {
    const form = init?.body instanceof FormData ? init.body : new FormData();
    const clientId = String(form.get("client_id") ?? "");
    const again = meals.find((m) => m.note_id === `note-${clientId}`);
    if (again) return json(again);
    if (deletedNotes.has(`note-${clientId}`)) return json({ detail: "meal was deleted" }, 409);
    const id = `m-new-${++seq}`;
    const photoIds = form
      .getAll("photo")
      .filter((p): p is File => p instanceof Blob)
      .map((photo, i) => {
        const photoId = i === 0 ? `att-${id}` : `att-${id}-${i + 1}`;
        keepMockFoodPhoto(photoId, URL.createObjectURL(photo));
        return photoId;
      });
    const photoId = photoIds[0] ?? null;
    const eatenAt = String(form.get("eaten_at") ?? "") || new Date().toISOString();
    const note = String(form.get("note") ?? "") || null;
    const made = meal(id, eatenAt, labelFor(eatenAt), [], {
      note_id: `note-${clientId}`,
      status: "estimating",
      photo_attachment_id: photoId,
      photo_attachment_ids: photoIds,
      note_text: note,
      approved_at: null,
    });
    meals.push(made);
    pollsLeft.set(id, 3);
    return json(made);
  }

  const byClient = path.match(/^\/api\/food\/meals\/by-client\/([^/]+)$/);
  if (byClient && method === "DELETE") {
    const note = `note-${decodeURIComponent(byClient[1] ?? "")}`;
    meals = meals.filter((m) => m.note_id !== note);
    deletedNotes.add(note);
    return new Response(null, { status: 204 });
  }

  const mealPath = path.match(
    /^\/api\/food\/meals\/([^/]+)(\/estimate|\/items|\/approve|\/note|\/time|\/after|\/leftovers|\/adjust|\/adjust\/approve|\/portion)?$/,
  );
  if (mealPath) {
    const id = decodeURIComponent(mealPath[1] ?? "");
    const found = meals.find((m) => m.id === id);
    if (!found) return json({ detail: "meal not found" }, 404);
    const tail = mealPath[2] ?? "";
    if (tail === "" && method === "DELETE") {
      deletedNotes.add(found.note_id);
      meals = meals.filter((m) => m.id !== id);
      return new Response(null, { status: 204 });
    }
    if (tail === "" && method === "GET") {
      if (found.adjust_status === "estimating") return json(replace(adjusted(found)));
      if (found.leftovers_status === "estimating") return json(replace(leftOver(found)));
      if (found.status !== "estimating") return json(found);
      const left = (pollsLeft.get(id) ?? 0) - 1;
      pollsLeft.set(id, left);
      // The estimate's account grows a step per poll, as the box writes it (F8b).
      const said = MOCK_ACCOUNT.slice(0, MOCK_ACCOUNT.length - Math.max(0, left)).join("");
      if (left > 0) return json(replace({ ...found, analysis: said }));
      const lines = found.photo_attachment_id ? SAUSAGE : fromWords(found.note_text ?? "");
      const counted = items(id, lines).map((it, i) =>
        i === 0 ? { ...it, ref_source: "usda" as const, ref_name: "Sausage, pork, cooked" } : it,
      );
      return json(
        replace({ ...found, status: "ready", items: counted, analysis: MOCK_ACCOUNT.join("") }),
      );
    }
    if (tail === "/approve" && method === "POST") {
      if (found.approved_at) return json(found);
      if (found.status === "estimating") return json({ detail: "still counting this meal" }, 409);
      if (found.items.length === 0)
        return json({ detail: "add a line before logging this meal" }, 409);
      return json(replace({ ...found, status: "ready", approved_at: new Date().toISOString() }));
    }
    if (tail === "/note" && method === "PUT") {
      const note = String((body as { note?: unknown }).note ?? "").trim() || null;
      if (!note && !found.photo_attachment_id)
        return json({ detail: "a meal needs a photo or a note" }, 422);
      if (found.approved_at) return json(replace({ ...found, note_text: note }));
      pollsLeft.set(id, 2);
      return json(replace({ ...found, note_text: note, status: "estimating", items: [] }));
    }
    if (tail === "/time" && method === "PUT") {
      const at = new Date(String((body as { eaten_at?: unknown }).eaten_at ?? ""));
      if (Number.isNaN(at.getTime())) return json({ detail: "eaten_at is not an ISO time" }, 422);
      if (at.getTime() > Date.now() + 5 * 60_000)
        return json({ detail: "a meal can't be eaten in the future" }, 422);
      return json(
        replace({ ...found, eaten_at: at.toISOString(), meal_label: labelFor(at.toISOString()) }),
      );
    }
    if (tail === "/after" && method === "POST") {
      if (found.status !== "ready" || found.items.length === 0)
        return json({ detail: "the meal needs its count before an after photo" }, 409);
      const form = init?.body instanceof FormData ? init.body : null;
      const sent = form?.get("photo") ?? null;
      const said = form?.get("note");
      if (sent instanceof Blob) keepMockFoodPhoto(`after-${id}`, URL.createObjectURL(sent));
      return json(
        replace({
          ...found,
          after_photo_attachment_id: `after-${id}`,
          after_note: typeof said === "string" && said.trim() ? said.trim() : null,
          leftovers_status: "estimating",
          leftovers_note: null,
        }),
      );
    }
    if (tail === "/after" && method === "DELETE") {
      const whole = found.items.map((it) =>
        it.left_share == null
          ? it
          : { ...it, grams: it.served_grams ?? it.grams, kcal: it.served_kcal ?? it.kcal },
      );
      return json(
        replace({
          ...found,
          items: whole.map((it) => ({
            ...it,
            served_grams: null,
            served_kcal: null,
            left_share: null,
          })),
          kcal: whole.reduce((n, it) => n + (it.kcal ?? 0), 0),
          after_photo_attachment_id: null,
          after_note: null,
          leftovers_status: null,
          leftovers_note: null,
        }),
      );
    }
    if (tail === "/adjust" && method === "POST") {
      const said = String((body as { text?: unknown }).text ?? "").trim();
      if (!said) return json({ detail: "say what to change" }, 422);
      if (found.status !== "ready" || found.items.length === 0)
        return json({ detail: "the meal needs its count before it can be adjusted" }, 409);
      return json(
        replace({ ...found, adjust_status: "estimating", adjust_text: said, adjust_note: null }),
      );
    }
    if (tail === "/portion" && method === "PUT") {
      const portion = Number((body as { portion?: unknown }).portion);
      if (!(portion >= 0.25 && portion <= 4)) return json({ detail: "portion out of range" }, 422);
      if (found.status !== "ready" || found.items.length === 0)
        return json({ detail: "the meal needs its count before its portion can change" }, 409);
      const f = portion / (found.portion ?? 1);
      const by = (n: number | null) => (n === null ? null : Math.round(n * f * 10) / 10);
      const items = found.items.map((it) => ({
        ...it,
        grams: by(it.grams),
        kcal: by(it.kcal),
        protein_g: by(it.protein_g),
        carbs_g: by(it.carbs_g),
        fat_g: by(it.fat_g),
      }));
      const sum = (k: "kcal" | "protein_g" | "carbs_g" | "fat_g") =>
        items.reduce((n, it) => n + (it[k] ?? 0), 0);
      return json(
        replace({
          ...found,
          items,
          portion,
          kcal: sum("kcal"),
          protein_g: sum("protein_g"),
          carbs_g: sum("carbs_g"),
          fat_g: sum("fat_g"),
        }),
      );
    }
    if (tail === "/adjust/approve" && method === "POST") {
      if (found.adjust_status !== "proposed")
        return json({ detail: "there is no change waiting on this meal" }, 409);
      const items = adjustedItems(found);
      return json(
        replace({
          ...found,
          items,
          kcal: items.reduce((n, it) => n + (it.kcal ?? 0), 0),
          adjust_status: "ready",
          adjust_proposal: null,
        }),
      );
    }
    if (tail === "/adjust" && method === "DELETE") {
      return json(
        replace({
          ...found,
          adjust_status: null,
          adjust_text: null,
          adjust_note: null,
          adjust_proposal: null,
        }),
      );
    }
    if (tail === "/leftovers" && method === "POST") {
      return json(replace({ ...found, leftovers_status: "estimating" }));
    }
    if (tail === "/estimate" && method === "POST") {
      if (found.status === "ready") return json({ detail: "meal is already estimated" }, 409);
      pollsLeft.set(id, 2);
      return json(replace({ ...found, status: "estimating", items: [], analysis: "" }));
    }
    if (tail === "/items" && method === "POST") {
      const add = body as NewItem;
      // A `plain` line is the review sheet's own placeholder: added as typed, no usual matched.
      const usual = add.plain
        ? undefined
        : usuals.find((u) => u.name.toLowerCase() === add.name.toLowerCase());
      const line: FoodItem = {
        id: `${id}-i${found.items.length}-${++seq}`,
        position: found.items.length,
        name: add.name,
        grams: add.grams ?? usual?.grams ?? null,
        kcal: add.kcal ?? usual?.kcal ?? null,
        protein_g: null,
        carbs_g: null,
        fat_g: null,
        source: usual ? "usual" : "owner",
      };
      return json(replace({ ...found, items: [...found.items, line] }));
    }
  }

  const itemPath = path.match(/^\/api\/food\/items\/([^/]+)$/);
  if (itemPath) {
    const hit = findItem(decodeURIComponent(itemPath[1] ?? ""));
    if (!hit) return json({ detail: "item not found" }, 404);
    if (method === "DELETE") {
      return json(replace({ ...hit.meal, items: hit.meal.items.filter((i) => i !== hit.item) }));
    }
    if (method === "PATCH") {
      const patch = body as ItemPatch;
      const next = patchItem(hit.item, patch);
      if (patch.remember) {
        const known = usuals.find((u) => u.name.toLowerCase() === next.name.toLowerCase());
        if (known) Object.assign(known, { grams: next.grams, kcal: next.kcal });
        else usuals.push({ name: next.name, grams: next.grams, kcal: next.kcal });
      }
      return json(
        replace({
          ...hit.meal,
          items: hit.meal.items.map((i) => (i.id === hit.item.id ? next : i)),
        }),
      );
    }
  }

  if (path === "/api/food/log" && method === "GET") {
    const tz = Number(url.searchParams.get("tz_offset_minutes") ?? 0);
    const before = url.searchParams.get("before") ?? shiftDate(localDate(), 1);
    const kinds = (url.searchParams.get("kinds") ?? "meal,weight,review").split(",");
    return json(log(before, Number(url.searchParams.get("days") ?? 14), tz, kinds));
  }

  if (path === "/api/food/favourites" && method === "GET") {
    return json(
      [...favourites].sort((a, b) => b.times_used - a.times_used || a.name.localeCompare(b.name)),
    );
  }
  if (path === "/api/food/favourites" && method === "POST") {
    const { meal_id, name } = body as { meal_id: string; name: string };
    const from = meals.find((m) => m.id === meal_id);
    if (!from) return json({ detail: "meal not found" }, 404);
    if (!from.approved_at)
      return json({ detail: "log this meal before making it a favorite" }, 409);
    if (favourites.some((f) => f.name.toLowerCase() === name.trim().toLowerCase()))
      return json({ detail: "a favorite already has that name" }, 409);
    if (favourites.length >= MAX_FAVOURITES)
      return json(
        { detail: `there are ${MAX_FAVOURITES} favorites already; delete one first` },
        409,
      );
    const made = favourite(
      `fav-${++seq}`,
      name.trim(),
      from.items.map(
        (i): Line => [
          i.name,
          i.grams ?? 0,
          i.kcal ?? 0,
          i.protein_g ?? 0,
          i.carbs_g ?? 0,
          i.fat_g ?? 0,
        ],
      ),
      0,
    );
    favourites.push(made);
    return json(made);
  }
  const favPath = path.match(/^\/api\/food\/favourites\/([^/]+)(\/log)?$/);
  if (favPath) {
    const id = decodeURIComponent(favPath[1] ?? "");
    const fav = favourites.find((f) => f.id === id);
    if (!fav) return json({ detail: "favorite not found" }, 404);
    if (!favPath[2] && method === "DELETE") {
      favourites = favourites.filter((f) => f.id !== id);
      return new Response(null, { status: 204 });
    }
    if (!favPath[2] && method === "PATCH") {
      const { name } = body as { name: string };
      if (favourites.some((f) => f.id !== id && f.name.toLowerCase() === name.trim().toLowerCase()))
        return json({ detail: "a favorite already has that name" }, 409);
      fav.name = name.trim();
      return json(fav);
    }
    if (favPath[2] && method === "POST") {
      const entry = body as { client_id: string; eaten_at?: string };
      const again = meals.find((m) => m.note_id === `note-${entry.client_id}`);
      if (again) return json(again);
      const eatenAt = entry.eaten_at ?? new Date().toISOString();
      fav.times_used += 1;
      fav.last_used_at = new Date().toISOString();
      const made = meal(
        `m-new-${++seq}`,
        eatenAt,
        labelFor(eatenAt),
        fav.items.map((i): Line => [i.name, i.grams, i.kcal, i.protein_g, i.carbs_g, i.fat_g]),
        { note_id: `note-${entry.client_id}`, photo_attachment_id: null, approved_at: eatenAt },
        "owner",
      );
      meals.push(made);
      return json(made);
    }
  }

  if (path === "/api/food/burned" && method === "PUT") {
    const { days, from, to } = body as { days: BurnedDay[]; from?: string; to?: string };
    if (from && to) {
      for (const date of [...burned.keys()]) if (date >= from && date <= to) burned.delete(date);
    }
    for (const d of days) burned.set(d.date, d.kcal);
    return json({ saved: new Set(days.map((d) => d.date)).size });
  }
  if (path === "/api/food/burned" && method === "DELETE") {
    burned.clear();
    return new Response(null, { status: 204 });
  }
  if (path === "/api/food/sleep" && method === "PUT") {
    const { sessions, from, to } = body as { sessions: SleepSession[]; from?: string; to?: string };
    const sent = new Set(sessions.map((s) => s.id));
    if (from && to) {
      for (const [id, s] of [...sleeps])
        if (s.night >= from && s.night <= to && !sent.has(id)) sleeps.delete(id);
    }
    for (const s of sessions) sleeps.set(s.id, s);
    return json({ saved: sent.size });
  }
  if (path === "/api/food/heart" && method === "PUT") {
    const { days, from, to } = body as { days: HeartDay[]; from?: string; to?: string };
    if (from && to) {
      for (const date of [...heart.keys()]) if (date >= from && date <= to) heart.delete(date);
    }
    for (const d of days) heart.set(d.date, d);
    return json({ saved: new Set(days.map((d) => d.date)).size });
  }
  if ((path === "/api/food/sleep" || path === "/api/food/heart") && method === "DELETE") {
    (path.endsWith("sleep") ? sleeps : heart).clear();
    return new Response(null, { status: 204 });
  }

  if (path === "/api/food/weight" && method === "POST") {
    const add = body as NewWeight;
    const entry: WeightEntry = {
      id: `w-new-${++seq}`,
      note_id: `note-${add.client_id}`,
      measured_at: add.measured_at ?? new Date().toISOString(),
      value: add.value,
      unit: add.unit,
    };
    weights.push(entry);
    return json(entry);
  }
  if (path === "/api/food/weight" && method === "GET") {
    const days = Number(url.searchParams.get("days") ?? 30);
    const since = Date.now() - days * 86_400_000;
    return json(weights.filter((w) => new Date(w.measured_at).getTime() >= since));
  }
  const weightPath = path.match(/^\/api\/food\/weight\/([^/]+)$/);
  if (weightPath && method === "DELETE") {
    weights = weights.filter((w) => w.id !== decodeURIComponent(weightPath[1] ?? ""));
    return new Response(null, { status: 204 });
  }
  if (weightPath && method === "PATCH") {
    const entry = weights.find((w) => w.id === decodeURIComponent(weightPath[1] ?? ""));
    if (!entry) return json({ detail: "weight not found" }, 404);
    Object.assign(entry, body as WeightPatch);
    return json(entry);
  }
  return json({ detail: "Not Found" }, 404);
}

/** `?health=ask|on`: a phone bridge with Health Connect, as android HealthBridge.kt answers. */
export function installMockHealth(): void {
  const mode = new URLSearchParams(globalThis.location?.search ?? "").get("health");
  if ((mode !== "ask" && mode !== "on" && mode !== "partial") || window.__jbrainNative) return;
  let granted = mode !== "ask";
  // `partial`: calories held, the other types not yet; a request allows them all.
  let scope = mode === "on" ? "all" : mode === "partial" ? "partial" : "none";
  window.__jbrainNative = {
    version: 1,
    capabilities: () => ["watch.v1", "health.v1"],
    call: async (name, args = {}) => {
      // `partial` holds calories alone, so sleep and heart are off until More is allowed.
      const types = () => ({ burned: granted, sleep: scope === "all", heart: scope === "all" });
      if (name === "health.status")
        return { ok: true, available: "ready", granted, scope, types: types() };
      if (name === "health.request") {
        granted = true;
        scope = "all";
        return { ok: true, granted, scope, types: types() };
      }
      if (name === "health.sleep" || name === "health.heart") {
        if (scope !== "all") return { ok: false, fix: "NOT_GRANTED" };
        const to = String(args.to);
        const dates = Array.from({ length: 30 }, (_, i) => shiftDate(to, -i));
        if (name === "health.heart")
          return { ok: true, days: dates.map((date) => ({ date, resting: 57, min: 49, avg: 70 })) };
        const r = rng(to.charCodeAt(9));
        return {
          ok: true,
          sessions: dates.map((date) =>
            mockNight(`hc-${date}`, date, new Date(`${shiftDate(date, -1)}T23:20`), 420, r),
          ),
        };
      }
      if (name === "health.daily") {
        if (!granted) return { ok: false, fix: "NOT_GRANTED" };
        const to = String(args.to);
        const days = Array.from({ length: 30 }, (_, i) => shiftDate(to, -i)).map((date) => ({
          date,
          kcal: date === to ? 1520 : 2300 + ((date.charCodeAt(9) * 37) % 400),
        }));
        return { ok: true, days };
      }
      return { ok: false, fix: "UNKNOWN_CALL" };
    },
  };
}
