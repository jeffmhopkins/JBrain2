// Calories burned from Android Health Connect (docs/plans/FOOD_TRACKER_PLAN.md F3). The owner's
// watch fills Health Connect through the Google Health app; the phone app reads each local day's
// total back through its bridge (android health/HealthBridge.kt, capability "health.v1") and this
// page sends it to the box. A plain browser has no bridge and does none of it.

import { useCallback, useEffect, useRef, useState } from "react";
import { MOCK_MODE, api } from "../api/client";
import type { NativeBridge } from "../watchWalk";
import { localDate, shiftDate } from "./format";
import type { BurnedDay } from "./types";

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
/** With READ_HEALTH_DATA_HISTORY Health Connect gives more than its 30 days: one sync of a year. */
export const BACKFILL_DAYS = 365;
/** One bridge call and one PUT per chunk, well under the box's 400-day limit and small enough
 *  that each read of the watch's records stays a few pages. */
export const BACKFILL_CHUNK_DAYS = 60;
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

/** Reads the last SYNC_DAYS ending `today` and sends them to the box with that window, so a day
 *  whose watch records were removed goes from the box too: how many it saved, or null when the
 *  phone answered nothing it could vouch for (then nothing is sent, and nothing deleted). */
export async function syncBurned(b: NativeBridge, today: string): Promise<number | null> {
  return sendDays(b, shiftDate(today, -(SYNC_DAYS - 1)), today, true);
}

/** `prune` sends the window too, so the box drops the days in it the phone no longer has. */
async function sendDays(
  b: NativeBridge,
  from: string,
  to: string,
  prune: boolean,
): Promise<number | null> {
  const answer = await b.call("health.daily", { from, to });
  if (!answer.ok) return null;
  const days = parseDays(answer.days).filter((d) => d.date >= from && d.date <= to);
  return prune ? api.foodPutBurned(days, { from, to }) : api.foodPutBurned(days);
}

/** The year's days before the recent SYNC_DAYS, in BACKFILL_CHUNK_DAYS chunks newest first, sent
 *  add-only: Health Connect deletes old records on its own schedule and a new phone starts
 *  empty, so a day the phone no longer holds is not a day the watch never counted. How many days
 *  it saved, or null when a chunk failed (the chunks before it are kept). */
export async function backfillBurned(b: NativeBridge, today: string): Promise<number | null> {
  const first = shiftDate(today, -(BACKFILL_DAYS - 1));
  let saved = 0;
  for (let to = shiftDate(today, -SYNC_DAYS); to >= first; ) {
    const start = shiftDate(to, -(BACKFILL_CHUNK_DAYS - 1));
    const from = start > first ? start : first;
    const got = await sendDays(b, from, to, false).catch(() => null);
    if (got === null) return null;
    saved += got;
    to = shiftDate(from, -1);
  }
  return saved;
}

function backfilled(): boolean {
  try {
    return localStorage.getItem(BACKFILLED_KEY) !== null;
  } catch {
    return false;
  }
}

function markBackfilled(today: string): void {
  try {
    localStorage.setItem(BACKFILLED_KEY, today);
    localStorage.removeItem(BACKFILL_TRIES_KEY);
  } catch {
    // Private mode: the year is read again next visit, which costs only time.
  }
}

/** Counts a failed backfill; true once it has had its BACKFILL_TRIES. */
function outOfTries(): boolean {
  try {
    const n = Number(localStorage.getItem(BACKFILL_TRIES_KEY) ?? 0) + 1;
    localStorage.setItem(BACKFILL_TRIES_KEY, String(n));
    return n >= BACKFILL_TRIES;
  } catch {
    return false;
  }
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

/** Syncs on opening, on coming back to the screen, and whenever the local day turns over;
 *  `onSynced` hears of each sync the box took, so the screen reads its days again. */
export function useBurnedSync(onSynced: () => void) {
  const [state, setState] = useState<HealthState>("none");
  const [more, setMore] = useState<MoreState>("none");
  const [today, setToday] = useState(localDate);
  // A sync per return to the screen, since the watch may have synced meanwhile.
  const [visits, setVisits] = useState(0);
  const told = useRef(onSynced);
  told.current = onSynced;

  /** The last 30 days every time, first so Today's figure is fresh soonest; then, once, the rest
   *  of the year when Health Connect gives its history. */
  const sync = useCallback(async (b: NativeBridge, day: string, history: boolean) => {
    const saved = await syncBurned(b, day).catch(() => null);
    if (saved !== null) told.current();
    if (!history || backfilled()) return;
    const older = await backfillBurned(b, day);
    // A chunk that failed leaves the year to the next visit, a few times, then as far as it got.
    if (older !== null || outOfTries()) markBackfilled(day);
    told.current();
  }, []);

  useEffect(() => {
    const look = () => setToday(localDate());
    const back = () => {
      if (document.visibilityState !== "visible") return;
      look();
      setVisits((v) => v + 1);
    };
    const timer = setInterval(look, DAY_CHECK_MS);
    document.addEventListener("visibilitychange", back);
    return () => {
      clearInterval(timer);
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
      if (!status.granted) {
        setState(dismissed() ? "off" : "ask");
        return;
      }
      setState("on");
      setMore(
        status.scope === "partial" ? (dismissed(MORE_DISMISSED_KEY) ? "off" : "ask") : "none",
      );
      if (!gone) await sync(b, today, status.history === true);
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
      await sync(b, today, answer.history === true);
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
      await sync(b, today, answer.history === true);
      return;
    }
    if (refusedTwice(MORE_REFUSED_KEY)) putAway(MORE_DISMISSED_KEY);
    setMoreRefused(true);
    setMore("off");
    if (answer.history === true) await sync(b, today, true);
  }, [today, sync]);

  const dismissMore = useCallback(() => {
    putAway(MORE_DISMISSED_KEY);
    setMore("off");
  }, []);

  return { state, connect, dismiss, refused, more, allowMore, dismissMore, moreRefused };
}

export type BurnedSync = ReturnType<typeof useBurnedSync>;
