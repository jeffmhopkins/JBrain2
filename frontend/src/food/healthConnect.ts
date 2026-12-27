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
  const window = { from: shiftDate(today, -(SYNC_DAYS - 1)), to: today };
  const answer = await b.call("health.daily", window);
  if (!answer.ok) return null;
  const days = parseDays(answer.days).filter((d) => d.date >= window.from && d.date <= window.to);
  return api.foodPutBurned(days, window);
}

/** `none`: nothing to show (no bridge, or no Health Connect). `ask`: the prompt on Today.
 *  `off`: not granted and the prompt put away (Trends still offers Connect). `on`: granted. */
export type HealthState = "none" | "ask" | "off" | "on";

function dismissed(): boolean {
  try {
    return localStorage.getItem(PROMPT_DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

function putAway(): void {
  try {
    localStorage.setItem(PROMPT_DISMISSED_KEY, "1");
  } catch {
    // Private mode: the prompt comes back next visit, which is harmless.
  }
}

function forgetRefusals(): void {
  try {
    localStorage.removeItem(REFUSED_KEY);
  } catch {
    // Private mode kept no count either.
  }
}

/** Counts a refusal; true once Android has had its two asks. */
function refusedTwice(): boolean {
  try {
    const n = Number(localStorage.getItem(REFUSED_KEY) ?? 0) + 1;
    localStorage.setItem(REFUSED_KEY, String(n));
    return n >= 2;
  } catch {
    return false;
  }
}

/** How often an open page looks whether the local day has turned over. */
export const DAY_CHECK_MS = 60_000;

/** Syncs on opening, on coming back to the screen, and whenever the local day turns over;
 *  `onSynced` hears of each sync the box took, so the screen reads its days again. */
export function useBurnedSync(onSynced: () => void) {
  const [state, setState] = useState<HealthState>("none");
  const [today, setToday] = useState(localDate);
  // A sync per return to the screen, since the watch may have synced meanwhile.
  const [visits, setVisits] = useState(0);
  const told = useRef(onSynced);
  told.current = onSynced;

  const sync = useCallback(async (b: NativeBridge, day: string) => {
    const saved = await syncBurned(b, day).catch(() => null);
    if (saved !== null) told.current();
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
      if (!gone) await sync(b, today);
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
      await sync(b, today);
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

  return { state, connect, dismiss, refused };
}

export type BurnedSync = ReturnType<typeof useBurnedSync>;
