// The last answer a screen got, kept on this device so the next open paints it at once and
// the fresh read replaces it when it lands — instead of a blank card for the second the box
// takes to answer.
//
// Only what is listed in KEPT is ever written. A key is a review point, not a convenience:
// nothing from a firewalled domain (health, finance, location) and nothing whose stale copy
// could be acted on as current (whether an update is running, whether a service is up) goes
// on this list, because localStorage outlives the session and is readable by anyone holding
// the unlocked phone or a shared panel.
//
// Copies are stored under the signed-in principal's id, so a different principal on this
// device never reads them, and every copy goes at sign-out or an expired session
// (clearMediaCache) and when a different principal signs in.

import { useCallback, useState } from "react";

/** Every value that may be kept, with its shape version: bump the number when the type
 *  changes so an old copy is dropped instead of rendered against the new shape. */
const KEPT = {
  /** Ops's vitals, storage and memory numbers (`OpsMetrics`). */
  "ops.metrics": 1,
  /** The Music library's tracks (`GeneratedMusicOut[]`). */
  "music.library": 1,
  /** The RPG home's games, campaigns and characters. */
  "rpg.home": 1,
  /** The camera wall's cameras: names, aim and whether each answered (`CameraStatus[]`). */
  "cameras.status": 1,
  /** Settings → Desk panels' fleet (`PanelStatusOut[]`). */
  "panels.status": 1,
} as const;

export type LastValueKey = keyof typeof KEPT;

const PREFIX = "jbrain.last:";

/** A copy older than this is dropped rather than shown: a reading from last week is not
 *  "the last value" anyone means. */
export const MAX_AGE_MS = 24 * 60 * 60 * 1000;

interface Stored {
  v: number;
  at: number;
  value: unknown;
}

let owner: string | null = null;

function storage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    // Site data blocked: nothing is kept, every open just reads fresh.
    return null;
  }
}

const storageKey = (key: LastValueKey): string | null =>
  owner === null ? null : `${PREFIX}${owner}:${key}`;

function keys(s: Storage): string[] {
  const out: string[] = [];
  for (let i = 0; i < s.length; i++) {
    const k = s.key(i);
    if (k?.startsWith(PREFIX)) out.push(k);
  }
  return out;
}

/** Set during the app's render, before any screen reads, so the first paint finds its copy.
 *  A different principal than the copies were kept for drops them all. */
export function setLastValueOwner(principalId: string | null): void {
  if (principalId === owner) return;
  const was = owner;
  owner = principalId;
  // Signed out: clear again here, because the app can re-render as still signed in while the
  // sign-out's own clear waits on the box, and a poll in that window writes a fresh copy.
  if (principalId === null) {
    if (was !== null) clearLastValues();
    return;
  }
  const s = storage();
  if (!s) return;
  const mine = `${PREFIX}${principalId}:`;
  try {
    for (const k of keys(s)) if (!k.startsWith(mine)) s.removeItem(k);
  } catch {
    // Best-effort; the per-principal key already keeps them unread.
  }
}

/** Sign-out or an expired session: no kept value outlives it. The owner goes too, so a read
 *  still in flight as the session ends cannot write its answer back under it; the app's next
 *  render sets it again if someone is still signed in. */
export function clearLastValues(): void {
  owner = null;
  const s = storage();
  if (!s) return;
  try {
    for (const k of keys(s)) s.removeItem(k);
  } catch {
    // Best-effort, like every other device-side clear.
  }
}

export interface Kept<T> {
  value: T;
  /** When the box gave it, ms since the epoch on this device's clock. */
  at: number;
}

/** The kept copy of `key`, or null. Never throws: a missing copy just means a blank first
 *  paint, as before. */
export function readLastValue<T>(key: LastValueKey, now = Date.now()): Kept<T> | null {
  const s = storage();
  const k = storageKey(key);
  if (!s || k === null) return null;
  try {
    const text = s.getItem(k);
    if (text === null) return null;
    const got = JSON.parse(text) as Stored;
    // A copy stamped ahead of this clock would never age out, so it is dropped too.
    const age = typeof got.at === "number" ? now - got.at : Number.NaN;
    if (got.v !== KEPT[key] || !(age >= 0 && age <= MAX_AGE_MS)) {
      s.removeItem(k);
      return null;
    }
    return { value: got.value as T, at: got.at };
  } catch {
    return null;
  }
}

export function writeLastValue<T>(key: LastValueKey, value: T, now = Date.now()): void {
  const s = storage();
  const k = storageKey(key);
  if (!s || k === null) return;
  try {
    s.setItem(k, JSON.stringify({ v: KEPT[key], at: now, value } satisfies Stored));
  } catch {
    // Quota or blocked storage: the screen still has the value in memory.
  }
}

// Module scope so a screen that passes no trim still gets a stable setter.
const asIs = <T>(value: T): T => value;

/** `useState` for a value the box gives, opened on the last kept copy.
 *
 *  `keptAt` is the copy's time while what is on screen is still that copy, and null once a
 *  fresh value has been set — so a screen can say "as of" while it waits, or when the read
 *  fails and the copy is all there is.
 *
 *  `keep` trims what is written to the device; the screen still gets the whole value. It must
 *  be stable (module scope), and it is where a part not fit to outlive the session is left out. */
export function useLastValue<T>(
  key: LastValueKey,
  keep: (value: T) => T = asIs,
): [
  value: T | null,
  set: (next: T | ((prev: T | null) => T | null)) => void,
  keptAt: number | null,
] {
  const [state, setState] = useState<{ value: T | null; keptAt: number | null }>(() => {
    const kept = readLastValue<T>(key);
    return kept ? { value: kept.value, keptAt: kept.at } : { value: null, keptAt: null };
  });
  const set = useCallback(
    (next: T | ((prev: T | null) => T | null)) => {
      setState((s) => {
        const value =
          typeof next === "function" ? (next as (prev: T | null) => T | null)(s.value) : next;
        // Handing back what is already shown (a failed read keeping the copy, an edit with
        // nothing loaded to edit) is not a fresh value: the copy keeps its age and its stamp.
        if (value === s.value || value === null) return s;
        writeLastValue(key, keep(value));
        return { value, keptAt: null };
      });
    },
    [key, keep],
  );
  return [state.value, set, state.keptAt];
}
