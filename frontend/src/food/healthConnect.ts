// Calories burned, sleep and heart rate from Android Health Connect (docs/plans/FOOD_TRACKER_PLAN.md
// F3, F5). The owner's watch fills Health Connect through the Google Health app; the phone app
// reads them back through its bridge (android health/HealthBridge.kt, capability "health.v1") and
// this page sends them to the box. A plain browser has no bridge and does none of it.

import { useCallback, useEffect, useRef, useState } from "react";
import { MOCK_MODE, api } from "../api/client";
import type { NativeBridge } from "../watchWalk";
import { localDate, shiftDate } from "./format";
import type { BurnedDay, HeartDay, SleepSession, SleepStage } from "./types";

export const HEALTH_CAPABILITY = "health.v1";
/** Health Connect hands a new app only the 30 days before it was first granted, and a day's total
 *  can still grow after the watch syncs late, so each sync sends the last 30 again. */
export const SYNC_DAYS = 30;
export const PROMPT_DISMISSED_KEY = "jbrain.food.healthPrompt";
/** Refusals on Android's screen so far: it asks twice before it stops showing at all. */
export const REFUSED_KEY = "jbrain.food.healthRefused";
/** The same two for "Allow more health data": calories held, other types still to allow. */
export const MORE_DISMISSED_KEY = "jbrain.food.healthMorePrompt";
export const MORE_REFUSED_KEY = "jbrain.food.healthMoreRefused";
/** The day the year's backfill finished; once set, syncs go back to SYNC_DAYS. */
export const BACKFILLED_KEY = "jbrain.food.burned.backfilled";
// Each type has its own pair of keys (backfilledKey, backfillTriesKey); these two are burned's.
/** With READ_HEALTH_DATA_HISTORY Health Connect gives more than its 30 days: one sync of a year. */
export const BACKFILL_DAYS = 365;
/** One bridge call and one PUT per chunk, well under the box's 400-day limit and small enough
 *  that each read of the watch's records stays a few pages. */
export const BACKFILL_CHUNK_DAYS = 60;
/** A phone app that reads heart rate by the minute (`minutes` on its status) sends a routine
 *  sync's minutes for this many last days only, so the stored days' lines are filled apart. */
export const MINUTES_RECENT_DAYS = 3;
/** A week of minutes is 10,080 slices, inside the box's bound on one sync. */
export const MINUTES_CHUNK_DAYS = 7;
/** Chunks of the one-time fill a visit: a year's is 52, and spent at once it would use up Health
 *  Connect's read quota, and hold the visit's own syncs behind it. */
export const MINUTES_CHUNKS_PER_VISIT = 8;
/** The oldest day the one-time fill reached, so it goes on from there next visit. */
export const MINUTES_FILLED_KEY = "jbrain.food.heart.minutesFilledTo";
/** The day a routine sync last carried minutes: days that left the recent window while the page
 *  was not opened are filled from it on the next visit, or they would keep no line. */
export const MINUTES_SYNCED_KEY = "jbrain.food.heart.minutesSyncedOn";
/** Visits whose backfill failed so far; after BACKFILL_TRIES the year is left as it got. */
export const BACKFILL_TRIES_KEY = "jbrain.food.burned.backfillTries";
export const BACKFILL_TRIES = 3;

/** The phone's bridge, when it can read Health Connect. */
export function healthBridge(): NativeBridge | null {
  if (typeof window === "undefined") return null;
  const b = window.__jbrainNative;
  try {
    return b && b.version >= 1 && b.capabilities().includes(HEALTH_CAPABILITY) ? b : null;
  } catch {
    return null;
  }
}

/** The bridge's day list, kept only where it is a day and a sane figure. */
export function parseDays(raw: unknown): BurnedDay[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((d: unknown) => {
    if (typeof d !== "object" || d === null) return [];
    const { date, kcal } = d as { date?: unknown; kcal?: unknown };
    if (typeof date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return [];
    if (typeof kcal !== "number" || !Number.isFinite(kcal) || kcal < 0 || kcal > 20000) return [];
    return [{ date, kcal }];
  });
}

/** The sleep stages the box takes, by Health Connect's names. */
const STAGES = new Set([
  "awake",
  "sleeping",
  "out_of_bed",
  "light",
  "deep",
  "rem",
  "awake_in_bed",
  "unknown",
]);
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const MAX_SESSION_MS = 24 * 3600_000;
/** The box's caps on one session (api/food.py), checked here so one bad record never costs the
 *  whole sync its 422. */
export const MAX_STAGES = 300;

function instant(v: unknown): number | null {
  if (typeof v !== "string") return null;
  const t = Date.parse(v);
  return Number.isFinite(t) ? t : null;
}

/** The bridge's sleep sessions, kept only where the box would take them. */
export function parseSessions(raw: unknown): SleepSession[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((r: unknown) => {
    if (typeof r !== "object" || r === null) return [];
    const { id, night, start, end, stages, source } = r as Record<string, unknown>;
    if (typeof id !== "string" || id.trim() === "" || id.length > 200) return [];
    if (typeof night !== "string" || !DAY_RE.test(night)) return [];
    const a = instant(start);
    const b = instant(end);
    if (a === null || b === null || b <= a || b - a > MAX_SESSION_MS) return [];
    const spans = (Array.isArray(stages) ? stages : []).flatMap((st: unknown) => {
      if (typeof st !== "object" || st === null) return [];
      const { start: s0, end: s1, stage } = st as Record<string, unknown>;
      if (instant(s0) === null || instant(s1) === null) return [];
      if (typeof stage !== "string" || !STAGES.has(stage)) return [];
      return [{ start: s0 as string, end: s1 as string, stage: stage as SleepStage }];
    });
    const session: SleepSession = {
      id,
      night,
      start: start as string,
      end: end as string,
      stages: spans.slice(0, MAX_STAGES),
    };
    if (typeof source === "string" && source !== "" && source.length <= 200) {
      session.source = source;
    }
    return [session];
  });
}

/** The bridge's heart-rate days: a figure or a slice kept only where a heart beats at it, a day
 *  only with at least one of either. */
function beats(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v) && v >= 20 && v <= 250;
}

export function parseHeart(raw: unknown): HeartDay[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((d: unknown) => {
    if (typeof d !== "object" || d === null) return [];
    const row = d as Record<string, unknown>;
    if (typeof row.date !== "string" || !DAY_RE.test(row.date)) return [];
    const day: HeartDay = { date: row.date };
    for (const k of ["resting", "min", "avg", "max"] as const) {
      const v = row[k];
      if (beats(v)) day[k] = v;
    }
    if (Array.isArray(row.samples)) {
      day.samples = row.samples.flatMap((p: unknown): [number, number][] =>
        Array.isArray(p) && Number.isInteger(p[0]) && beats(p[1]) ? [[p[0], Math.round(p[1])]] : [],
      );
    }
    const figures = Object.keys(day).some((k) => k !== "date" && k !== "samples");
    return figures || (day.samples?.length ?? 0) > 0 ? [day] : [];
  });
}

/** What the page syncs from Health Connect (F5): one row per type, each with its bridge call,
 *  its reading of the answer, the box's PUT, and its own backfill keys, so a type that arrives
 *  after another's year was read still gets its year. */
export type HealthType = "burned" | "sleep" | "heart";

interface TypeSpec<Row> {
  call: string;
  read: (answer: Record<string, unknown>) => Row[];
  day: (row: Row) => string;
  put: (rows: Row[], window?: { from: string; to: string }) => Promise<number>;
}

const SPECS: { [K in HealthType]: TypeSpec<unknown> } = {
  burned: {
    call: "health.daily",
    read: (a) => parseDays(a.days),
    day: (r) => (r as BurnedDay).date,
    put: (rows, w) => api.foodPutBurned(rows as BurnedDay[], w),
  },
  sleep: {
    call: "health.sleep",
    read: (a) => parseSessions(a.sessions),
    day: (r) => (r as SleepSession).night,
    put: (rows, w) => api.foodPutSleep(rows as SleepSession[], w),
  },
  heart: {
    call: "health.heart",
    read: (a) => parseHeart(a.days),
    day: (r) => (r as HeartDay).date,
    put: (rows, w) => api.foodPutHeart(rows as HeartDay[], w),
  },
};

export const HEALTH_TYPES: HealthType[] = ["burned", "sleep", "heart"];

export function backfilledKey(type: HealthType): string {
  return `jbrain.food.${type}.backfilled`;
}

export function backfillTriesKey(type: HealthType): string {
  return `jbrain.food.${type}.backfillTries`;
}

/** Which types the phone holds the reads for. An app from before F5 says nothing of `types`:
 *  calories then goes by `granted`, and sleep and heart, which it cannot read, stay off. */
export function heldTypes(answer: Record<string, unknown>): HealthType[] {
  const types = answer.types;
  if (typeof types !== "object" || types === null) return answer.granted === true ? ["burned"] : [];
  const t = types as Record<string, unknown>;
  return HEALTH_TYPES.filter((k) => t[k] === true);
}

/** `prune` sends a window too, so the box drops the rows in it the phone no longer has. The
 *  window is only as old as the oldest day the phone answered with, and there is none when it
 *  answered with nothing: a phone whose permission was revoked, a new phone or a wiped Health
 *  Connect reads empty or short, and the box's saved days are not the phone's to unsay. */
async function send(
  b: NativeBridge,
  type: HealthType,
  from: string,
  to: string,
  prune: boolean,
  extra: Record<string, unknown> = {},
): Promise<number | null> {
  const spec = SPECS[type];
  const answer = await b.call(spec.call, { from, to, ...extra });
  if (!answer.ok) return null;
  const rows = spec.read(answer).filter((r) => spec.day(r) >= from && spec.day(r) <= to);
  if (rows.length === 0) return 0;
  if (!prune) return spec.put(rows);
  const oldest = rows.map(spec.day).reduce((a, d) => (d < a ? d : a));
  return spec.put(rows, { from: oldest, to });
}

/** Reads `type`'s last SYNC_DAYS ending `today` and sends them to the box with that window, so a
 *  row whose watch records were removed goes from the box too: how many it saved, or null when
 *  the phone answered nothing it could vouch for (then nothing is sent, and nothing deleted). */
export async function syncType(
  b: NativeBridge,
  type: HealthType,
  today: string,
): Promise<number | null> {
  return send(b, type, shiftDate(today, -(SYNC_DAYS - 1)), today, true);
}

export async function syncBurned(b: NativeBridge, today: string): Promise<number | null> {
  return syncType(b, "burned", today);
}

/** The year's days before the recent SYNC_DAYS, in BACKFILL_CHUNK_DAYS chunks newest first, sent
 *  add-only: Health Connect deletes old records on its own schedule and a new phone starts
 *  empty, so a day the phone no longer holds is not a day the watch never counted. How many it
 *  saved, or null when a chunk failed (the chunks before it are kept). */
export async function backfillType(
  b: NativeBridge,
  type: HealthType,
  today: string,
): Promise<number | null> {
  const first = shiftDate(today, -(BACKFILL_DAYS - 1));
  let saved = 0;
  for (let to = shiftDate(today, -SYNC_DAYS); to >= first; ) {
    const start = shiftDate(to, -(BACKFILL_CHUNK_DAYS - 1));
    const from = start > first ? start : first;
    const got = await send(b, type, from, to, false).catch(() => null);
    if (got === null) return null;
    saved += got;
    to = shiftDate(from, -1);
  }
  return saved;
}

/** Minutes for `from` to `to`, newest first and add-only, as the backfill is, at most
 *  `chunks` chunks: the oldest day reached, or null when none was (a read failed first, or
 *  `chunks` is 0). `done` hears each chunk saved, so a fill cut short is kept as far as it got. */
async function fillRange(
  b: NativeBridge,
  from: string,
  to: string,
  chunks: number,
  done: (reached: string) => void = () => {},
): Promise<{ ok: boolean; left: number }> {
  let end = to;
  let left = chunks;
  while (end >= from) {
    if (left === 0) return { ok: false, left };
    const start = shiftDate(end, -(MINUTES_CHUNK_DAYS - 1));
    const first = start > from ? start : from;
    const got = await send(b, "heart", first, end, false, { minutes: "all" }).catch(() => null);
    if (got === null) return { ok: false, left };
    left -= 1;
    done(first);
    end = shiftDate(first, -1);
  }
  return { ok: true, left };
}

/** The days since the last routine sync with minutes (`synced`) that have left the recent
 *  window, within the 30 days: whether they were all filled. None when there was no such sync,
 *  since the one-time fill covers those days. */
export async function fillGap(
  b: NativeBridge,
  today: string,
  synced: string | null,
): Promise<boolean> {
  if (synced === null) return true;
  const oldest = shiftDate(today, -(SYNC_DAYS - 1));
  const lastRecent = shiftDate(synced, -(MINUTES_RECENT_DAYS - 1));
  const from = lastRecent > oldest ? lastRecent : oldest;
  return (await fillRange(b, from, shiftDate(today, -MINUTES_RECENT_DAYS), SYNC_DAYS)).ok;
}

/** The one-time fill of the heart lines' minutes for the days before the routine sync's own:
 *  the 30 days, or the year with history, from the day before the oldest one filled, at most
 *  `chunks` chunks a call. Whether it reached the oldest day there is to fill. */
export async function fillMinutes(
  b: NativeBridge,
  today: string,
  history: boolean,
  chunks = MINUTES_CHUNKS_PER_VISIT,
): Promise<boolean> {
  const first = shiftDate(today, -((history ? BACKFILL_DAYS : SYNC_DAYS) - 1));
  const recent = shiftDate(today, -MINUTES_RECENT_DAYS);
  const done = readKey(MINUTES_FILLED_KEY);
  const to = done !== null && done <= recent ? shiftDate(done, -1) : recent;
  const r = await fillRange(b, first, to, chunks, (reached) =>
    writeKey(MINUTES_FILLED_KEY, reached),
  );
  return r.ok;
}

function readKey(key: string): string | null {
  try {
    const v = localStorage.getItem(key);
    return v !== null && DAY_RE.test(v) ? v : null;
  } catch {
    return null;
  }
}

function writeKey(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Private mode: the fill starts over next visit, which costs only time.
  }
}

export async function backfillBurned(b: NativeBridge, today: string): Promise<number | null> {
  return backfillType(b, "burned", today);
}

function backfilled(type: HealthType): boolean {
  try {
    return localStorage.getItem(backfilledKey(type)) !== null;
  } catch {
    return false;
  }
}

function markBackfilled(type: HealthType, today: string): void {
  try {
    localStorage.setItem(backfilledKey(type), today);
    localStorage.removeItem(backfillTriesKey(type));
  } catch {
    // Private mode: the year is read again next visit, which costs only time.
  }
}

/** Counts a failed backfill; true once it has had its BACKFILL_TRIES. */
function outOfTries(type: HealthType): boolean {
  try {
    const key = backfillTriesKey(type);
    const n = Number(localStorage.getItem(key) ?? 0) + 1;
    localStorage.setItem(key, String(n));
    return n >= BACKFILL_TRIES;
  } catch {
    return false;
  }
}

interface SyncArgs {
  b: NativeBridge;
  day: string;
  history: boolean;
  types: HealthType[];
}

/** `none`: nothing to show (no bridge, or no Health Connect). `ask`: the prompt on Today.
 *  `off`: not granted and the prompt put away (Trends still offers Connect). `on`: granted. */
export type HealthState = "none" | "ask" | "off" | "on";

function dismissed(key = PROMPT_DISMISSED_KEY): boolean {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function putAway(key = PROMPT_DISMISSED_KEY): void {
  try {
    localStorage.setItem(key, "1");
  } catch {
    // Private mode: the prompt comes back next visit, which is harmless.
  }
}

function forgetRefusals(key = REFUSED_KEY): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // Private mode kept no count either.
  }
}

/** Counts a refusal; true once Android has had its two asks. */
function refusedTwice(key = REFUSED_KEY): boolean {
  try {
    const n = Number(localStorage.getItem(key) ?? 0) + 1;
    localStorage.setItem(key, String(n));
    return n >= 2;
  } catch {
    return false;
  }
}

/** "Allow more health data", with calories already held: `none` when everything the phone offers
 *  is allowed (or calories isn't), `ask` for Today's card, `off` once put away (Trends keeps it). */
export type MoreState = "none" | "ask" | "off";

/** How often an open page looks whether the local day has turned over. */
export const DAY_CHECK_MS = 60_000;
/** How often an open, visible page syncs again: the watch hands Health Connect last night's
 *  sleep some time after waking, so a page opened first thing would otherwise wait for the
 *  owner to leave and come back before it showed. */
export const RESYNC_MS = 10 * 60_000;

/** Syncs on opening, on coming back to the screen, and whenever the local day turns over;
 *  `onSynced` hears of each sync the box took, so the screen reads its days again. */
export function useBurnedSync(onSynced: () => void) {
  const [state, setState] = useState<HealthState>("none");
  const [more, setMore] = useState<MoreState>("none");
  const [today, setToday] = useState(localDate);
  // The types the phone holds the reads for, as its last status said.
  const [held, setHeld] = useState<HealthType[]>([]);

  // A sync per return to the screen, since the watch may have synced meanwhile.
  const [visits, setVisits] = useState(0);
  const told = useRef(onSynced);
  told.current = onSynced;

  /** The last 30 days every time, first so Today's figure is fresh soonest; then, once, the rest
   *  of the year when Health Connect gives its history. */
  // One sync at a time: a return to the screen while one runs asks for one more after it,
  // with the latest day and types, instead of a second pass racing the first's PUTs.
  const running = useRef(false);
  const queued = useRef<SyncArgs | null>(null);
  // A type whose year failed this visit waits for the next visit, so a visit counts as one of
  // its BACKFILL_TRIES however often the screen comes back.
  const failedThisVisit = useRef(new Set<HealthType>());
  // The one-time fill goes once a visit: one cut short goes on from where it got next time.
  const minutesTried = useRef(false);
  // Whether the phone's app reads heart rate by the minute, as its last status said.
  const minutes = useRef(false);

  const runOnce = useCallback(async ({ b, day, history, types }: SyncArgs) => {
    // A type turned off on Health Connect's screen is skipped, never synced empty, which
    // would clear the box's copy of it.
    for (const type of types) {
      const saved = await syncType(b, type, day).catch(() => null);
      if (saved !== null) told.current();
      if (type !== "heart" || saved === null || !minutes.current) continue;
      // The days the recent window passed by since the last such sync, before it moves on.
      if (await fillGap(b, day, readKey(MINUTES_SYNCED_KEY))) writeKey(MINUTES_SYNCED_KEY, day);
    }
    if (minutes.current && types.includes("heart") && !minutesTried.current) {
      minutesTried.current = true;
      await fillMinutes(b, day, history);
      told.current();
    }
    if (!history) return;
    for (const type of types) {
      if (backfilled(type) || failedThisVisit.current.has(type)) continue;
      const older = await backfillType(b, type, day);
      // A chunk that failed leaves the year to the next visit, a few times, then as far as
      // it got.
      if (older === null) failedThisVisit.current.add(type);
      if (older !== null || outOfTries(type)) markBackfilled(type, day);
      told.current();
    }
  }, []);

  const sync = useCallback(
    async (b: NativeBridge, day: string, history: boolean, types: HealthType[]) => {
      if (running.current) {
        queued.current = { b, day, history, types };
        return;
      }
      running.current = true;
      try {
        let next: SyncArgs | null = { b, day, history, types };
        while (next) {
          queued.current = null;
          await runOnce(next);
          next = queued.current;
        }
      } finally {
        running.current = false;
      }
    },
    [runOnce],
  );

  useEffect(() => {
    const look = () => setToday(localDate());
    const back = () => {
      if (document.visibilityState !== "visible") return;
      look();
      setVisits((v) => v + 1);
    };
    const timer = setInterval(look, DAY_CHECK_MS);
    const again = setInterval(() => {
      if (document.visibilityState === "visible") setVisits((v) => v + 1);
    }, RESYNC_MS);
    document.addEventListener("visibilitychange", back);
    return () => {
      clearInterval(timer);
      clearInterval(again);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `visits` asks for the same sync again.
  useEffect(() => {
    let gone = false;
    void (async () => {
      if (MOCK_MODE) (await import("../api/mockFood")).installMockHealth();
      const b = healthBridge();
      if (!b) return;
      const status = await b.call("health.status").catch(() => null);
      if (gone || !status?.ok || status.available !== "ready") return;
      minutes.current = status.minutes === true;
      setHeld(heldTypes(status));
      if (!status.granted) {
        setState(dismissed() ? "off" : "ask");
        // Calories off is not everything off: sleep or heart rate still held still syncs.
        const held = heldTypes(status);
        if (held.length > 0) await sync(b, today, status.history === true, held);
        return;
      }
      setState("on");
      setMore(
        status.scope === "partial" ? (dismissed(MORE_DISMISSED_KEY) ? "off" : "ask") : "none",
      );
      if (!gone) await sync(b, today, status.history === true, heldTypes(status));
    })();
    return () => {
      gone = true;
    };
  }, [today, visits, sync]);

  const [refused, setRefused] = useState(false);

  const connect = useCallback(async () => {
    const b = healthBridge();
    if (!b) return;
    const answer = await b.call("health.request").catch(() => null);
    if (answer?.ok && answer.granted) {
      forgetRefusals();
      setRefused(false);
      setState("on");
      // Just asked for the lot: what was left out is not offered again on Today this visit, and
      // counts as the first of Android's two asks for the rest.
      if (answer.scope === "partial") {
        if (refusedTwice(MORE_REFUSED_KEY)) putAway(MORE_DISMISSED_KEY);
        setMore("off");
      } else {
        setMore("none");
      }
      await sync(b, today, answer.history === true, heldTypes(answer));
      return;
    }
    // Android shows its screen twice before it stops asking: after one no, Today offers it once
    // more on the next visit; after two it stays on Trends alone. Trends keeps a Connect either way.
    if (refusedTwice()) putAway();
    setRefused(true);
    setState("off");
  }, [today, sync]);

  const dismiss = useCallback(() => {
    putAway();
    setState("off");
  }, []);

  const [moreRefused, setMoreRefused] = useState(false);

  /** Health Connect's screen again for the types still not allowed; calories keeps syncing
   *  whatever the answer. The same two asks as Connect, then Trends alone with the hint. */
  const allowMore = useCallback(async () => {
    const b = healthBridge();
    if (!b) return;
    const answer = await b.call("health.request").catch(() => null);
    // The bridge failed, not the owner: nothing was refused, so nothing is counted.
    if (!answer?.ok) return;
    if (!answer.granted) {
      // Calories was turned off on that screen: back to Connect, as a refused connect leaves it.
      setMore("none");
      setState("off");
      return;
    }
    if (answer.scope === "all") {
      forgetRefusals(MORE_REFUSED_KEY);
      setMoreRefused(false);
      setMore("none");
      // History may have just been allowed: the year comes in now.
      await sync(b, today, answer.history === true, heldTypes(answer));
      return;
    }
    if (refusedTwice(MORE_REFUSED_KEY)) putAway(MORE_DISMISSED_KEY);
    setMoreRefused(true);
    setMore("off");
    if (answer.history === true) await sync(b, today, true, heldTypes(answer));
  }, [today, sync]);

  const dismissMore = useCallback(() => {
    putAway(MORE_DISMISSED_KEY);
    setMore("off");
  }, []);

  /** Today's "Check again": the same sync a return to the screen makes. */
  const checkAgain = useCallback(() => setVisits((v) => v + 1), []);

  return {
    state,
    connect,
    dismiss,
    refused,
    more,
    allowMore,
    dismissMore,
    moreRefused,
    held,
    checkAgain,
  };
}

export type BurnedSync = ReturnType<typeof useBurnedSync>;
