// The watched devices' history as the lanes draw it (docs/plans/LAN_DEVICES_PLAN.md L3; binding
// mock docs/mocks/lan-devices/c-timeline-lanes.html). The box keeps one row per stretch online;
// everything here is arithmetic over those, in epoch milliseconds, on the phone's own clock.

import type { LanDevice, LanSpan, LanWatchStatus } from "../api/client";

export const MINUTE = 60_000;
export const HOUR = 60 * MINUTE;
export const DAY = 24 * HOUR;
// A check every 30 s, ~10 s each, ~20 s when it also sweeps: past this a device online has
// missed one, and counts as offline once its own wait runs out.
const MISSED_MS = 75_000;
// The watch reports every round (30 s); a report older than this means the loop itself has
// stopped, so the last good check must not be shown as current.
const STALE_MS = 150_000;
// The first stretch opens at the device's first check, seconds after it was added, which is
// it being found, not it coming back.
const FIRST_CHECK_MS = 90_000;

/** One stretch online: `on` to `off` (when it was last seen), `noticed` when the box
 *  decided it had left. `off` null is still online. */
export interface Stretch {
  on: number;
  off: number | null;
  noticed: number | null;
}

const ms = (iso: string | null): number | null => (iso === null ? null : Date.parse(iso));

/** The device's stretches, oldest first. */
export function stretches(spans: LanSpan[]): Stretch[] {
  return spans
    .map((s) => ({
      on: Date.parse(s.online_at),
      off: ms(s.offline_at),
      noticed: ms(s.closed_at),
    }))
    .sort((a, b) => a.on - b.on);
}

/** The online parts of [from, to], clipped to now. */
export function clip(st: Stretch[], from: number, to: number, now: number): [number, number][] {
  const out: [number, number][] = [];
  for (const s of st) {
    const a = Math.max(s.on, from);
    const b = Math.min(s.off ?? now, to, now);
    if (b > a) out.push([a, b]);
  }
  return out;
}

/** When watching it really began: its first check, when that opened its first stretch
 *  (seconds after it was added, as `transitions` reads it), else when it was added. The
 *  seconds before the first check are it being found, not it being away. */
function watchStart(st: Stretch[], created: number): number {
  let first: number | null = null;
  for (const s of st) if (first === null || s.on < first) first = s.on;
  return first !== null && first >= created && first - created <= FIRST_CHECK_MS ? first : created;
}

/** The watched part of [from, to] (from when watching began, up to `upTo`: now, or where
 *  the box stopped being able to look), and its offline parts, oldest first: one pass over
 *  the stretches, sorted here and merged where they overlap, so the online time is the
 *  window less the gaps and can never be counted twice. */
function split(
  st: Stretch[],
  created: number,
  from: number,
  to: number,
  upTo: number,
): { a: number; b: number; gaps: [number, number][] } | null {
  const a = Math.max(from, watchStart(st, created));
  const b = Math.min(to, upTo);
  if (b <= a) return null;
  const out: [number, number][] = [];
  let at = a;
  for (const [x, y] of clip(st, a, b, upTo).sort((p, q) => p[0] - q[0])) {
    if (x > at) out.push([at, x]);
    at = Math.max(at, y);
  }
  if (b > at) out.push([at, b]);
  return { a, b, gaps: out };
}

/** The offline parts of [from, to]: watched time with no stretch online, oldest first.
 *  Before watching began, and after `upTo` (the gray), it is neither online nor offline. */
export function gaps(
  st: Stretch[],
  created: number,
  from: number,
  to: number,
  upTo: number,
): [number, number][] {
  return split(st, created, from, to, upTo)?.gaps ?? [];
}

/** The watched time of [from, to] split into online and offline milliseconds; null when
 *  none of the window has happened while it was watched. The share, the downtime and the
 *  offline rows all come from `split`, so they always add up. */
export function watchedTime(
  st: Stretch[],
  created: number,
  from: number,
  to: number,
  upTo: number,
): { online: number; offline: number } | null {
  const w = split(st, created, from, to, upTo);
  if (w === null) return null;
  const offline = w.gaps.reduce((t, [x, y]) => t + y - x, 0);
  return { online: w.b - w.a - offline, offline };
}

/** The share of [from, to] it was online, counted only from when it was added and up to
 *  now; null when none of the window has happened while it was watched. */
export function uptime(
  st: Stretch[],
  created: number,
  from: number,
  to: number,
  now: number,
): number | null {
  const t = watchedTime(st, created, from, to, now);
  return t === null ? null : t.online / (t.online + t.offline);
}

export interface LanEvent {
  id: string;
  name: string;
  at: number;
  edge: "online" | "offline";
  /** For "offline": when the box noticed, a wait after `at`. */
  noticed?: number;
}

/** Each change of a device's state in [from, to], newest first. */
export function transitions(
  d: Pick<LanDevice, "id" | "name" | "created_at" | "offline_after_s">,
  st: Stretch[],
  from: number,
  to: number,
): LanEvent[] {
  const created = Date.parse(d.created_at);
  const out: LanEvent[] = [];
  for (const s of st) {
    if (s.on - created > FIRST_CHECK_MS && s.on >= from && s.on <= to) {
      out.push({ id: d.id, name: d.name, at: s.on, edge: "online" });
    }
    if (s.off !== null && s.off >= from && s.off <= to) {
      const noticed = s.noticed ?? s.off + d.offline_after_s * 1000;
      out.push({ id: d.id, name: d.name, at: s.off, edge: "offline", noticed });
    }
  }
  return out.sort((a, b) => b.at - a.at);
}

/** When a task on this device would have run: the box acts on "offline" when it notices,
 *  on "online" as it comes back. Newest first. */
export function runsOf(events: LanEvent[], edge: "online" | "offline", now: number): number[] {
  return events
    .filter((e) => e.edge === edge)
    .map((e) => (e.edge === "offline" ? (e.noticed ?? e.at) : e.at))
    .filter((t) => t <= now)
    .sort((a, b) => b - a);
}

export function localMidnight(t: number): number {
  const d = new Date(t);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

/** Local midnight `n` days before the day `t` falls on (DST-safe: by the calendar). */
export function daysBefore(t: number, n: number): number {
  const d = new Date(localMidnight(t));
  d.setDate(d.getDate() - n);
  return d.getTime();
}

export function clock(t: number): string {
  return new Date(t).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
  });
}

const WEEKDAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export function weekday(t: number): string {
  return WEEKDAY[new Date(t).getDay()] ?? "";
}

/** "2:31 PM", "yesterday 2:31 PM", or "Mon 2:31 PM". */
export function when(t: number, now: number): string {
  const day = localMidnight(t);
  if (day === localMidnight(now)) return clock(t);
  if (day === daysBefore(now, 1)) return `yesterday ${clock(t)}`;
  return `${weekday(t)} ${clock(t)}`;
}

/** "under a minute", "35 min", "2 h 10 min", "1 d 3 h". */
export function dur(millis: number): string {
  const mins = Math.round(millis / MINUTE);
  if (mins < 1) return "under a minute";
  if (mins < 60) return `${mins} min`;
  if (mins < 1440) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m ? `${h} h ${m} min` : `${h} h`;
  }
  const d = Math.floor(mins / 1440);
  const h = Math.floor((mins % 1440) / 60);
  return h ? `${d} d ${h} h` : `${d} d`;
}

/** A duration where a phone has room for six characters: "2h 35m", "35m", "<1m", "1d 3h".
 *  Null (no watched time) is a dash. */
export function durShort(millis: number | null): string {
  if (millis === null) return "—";
  const mins = Math.round(millis / MINUTE);
  if (mins < 1) return millis > 0 ? "<1m" : "0m";
  if (mins < 60) return `${mins}m`;
  if (mins < 1440) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m ? `${h}h ${m}m` : `${h}h`;
  }
  const d = Math.floor(mins / 1440);
  const h = Math.floor((mins % 1440) / 60);
  return h ? `${d}d ${h}h` : `${d}d`;
}

/** A share as a whole percent. With a minute or more down (`downMs`, the downtime shown
 *  beside it) it reads 99% at most: 100% beside "4m off" says two things at once. Under a
 *  minute shows no downtime, and the share rounds as it is. */
export function pct(f: number | null, downMs = 0): string {
  if (f === null) return "—";
  const p = Math.round(f * 100);
  return `${p === 100 && downMs >= MINUTE ? 99 : p}%`;
}

/** The share of a watched time, as `pct` reads it. */
export function share(t: { online: number; offline: number } | null): string {
  return t === null ? pct(null) : pct(t.online / (t.online + t.offline), t.offline);
}

/** A tick's label: "12 AM", "6 AM", "noon", "6 PM"; "2:30 PM" off the hour. */
export function tickLabel(t: number): string {
  const d = new Date(t);
  const h = d.getHours();
  if (d.getMinutes() !== 0) return clock(t);
  if (h === 12) return "noon";
  return d.toLocaleTimeString("en-US", { hour: "numeric" });
}

/** The local times in (from, to) that are a whole multiple of `stepMin` minutes into
 *  their day: every six hours by default. */
export function ticks(from: number, to: number, stepMin = 360): number[] {
  const out: number[] = [];
  const d = new Date(localMidnight(from));
  // Calendar steps, so a DST night still lands on 6 AM.
  while (d.getTime() <= to) {
    if (d.getTime() > from && d.getTime() < to) out.push(d.getTime());
    if (stepMin >= 60) d.setHours(d.getHours() + stepMin / 60);
    else d.setMinutes(d.getMinutes() + stepMin);
  }
  return out;
}

/** The local midnights in (from, to). */
export function midnights(from: number, to: number): number[] {
  const out: number[] = [];
  const d = new Date(localMidnight(from));
  d.setDate(d.getDate() + 1);
  while (d.getTime() < to) {
    out.push(d.getTime());
    d.setDate(d.getDate() + 1);
  }
  return out;
}

/** The watch's report as it stands now: one gone stale reads as failed. */
export function liveWatch(w: LanWatchStatus | null, now: number): LanWatchStatus | null {
  if (w && w.state !== "failed" && now - Date.parse(w.at) > STALE_MS) {
    return { ...w, state: "failed" };
  }
  return w;
}

/** Where the lanes turn gray: from the last check that looked, while the box can't look or
 *  isn't allowed to (location sharing off). Null while it is watching. */
export function unknownFrom(watch: LanWatchStatus | null, now: number): number | null {
  const w = liveWatch(watch, now);
  if (w === null || w.state === "ok") return null;
  return w.checked_at ? Math.min(now, Date.parse(w.checked_at)) : now;
}

export type Tone = "ok" | "bad" | "warn" | "unk";

export interface DeviceStatus {
  tone: Tone;
  word: string;
  line: string;
  short: string;
  /** A device online that missed its last check: when it was last seen. */
  missedFrom: number | null;
}

/** What a device's state reads as now, with the watch's own state first: a box that can't
 *  look at the network says so rather than showing everyone where they last were. */
export function deviceStatus(
  d: LanDevice,
  now: number,
  reported: LanWatchStatus | null,
): DeviceStatus {
  const none = { missedFrom: null };
  const watch = liveWatch(reported, now);
  if (watch?.state === "failed") {
    const since = ms(watch.checked_at);
    return {
      ...none,
      tone: "unk",
      word: "Unknown",
      line: since === null ? "Not checked yet" : `Not checked since ${when(since, now)}`,
      short: "Unknown",
    };
  }
  if (watch?.state === "paused") {
    return {
      ...none,
      tone: "unk",
      word: "Not checked",
      line: "Location sharing is off",
      short: "Not checked",
    };
  }
  if (d.online === null) {
    return {
      ...none,
      tone: "unk",
      word: "Not seen yet",
      line: "Not seen yet · checking every 30 s",
      short: "Not seen yet",
    };
  }
  const since = ms(d.state_since) ?? Date.parse(d.created_at);
  const seen = ms(d.last_seen_at);
  if (d.online && seen !== null && now - seen > MISSED_MS) {
    return {
      tone: "warn",
      word: "Missed a check",
      line: `Last seen ${clock(seen)} · offline at ${clock(seen + d.offline_after_s * 1000)} unless it answers`,
      short: "Missed a check",
      missedFrom: seen,
    };
  }
  if (d.online) {
    return {
      ...none,
      tone: "ok",
      word: "Online",
      line: `Online since ${when(since, now)}`,
      short: `Online ${dur(now - since)}`,
    };
  }
  return {
    ...none,
    tone: "bad",
    word: "Offline",
    line: `Offline since ${when(since, now)}`,
    short: `Offline ${dur(now - since)}`,
  };
}

const MAC_RE = /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/;

/** `aa:bb:cc:dd:ee:ff` from dashes, dots, none or upper case, as the box stores it; null
 *  when it isn't one. Mirrors backend lanwatch/mac.py. */
export function normalMac(value: string): string | null {
  if (value.length > 32 || /[^0-9a-fA-F:.\- ]/.test(value)) return null;
  const hex = value.toLowerCase().replace(/[^0-9a-f]/g, "");
  if (hex.length !== 12) return null;
  const mac = hex.match(/../g)?.join(":") ?? "";
  return MAC_RE.test(mac) ? mac : null;
}

/** The locally administered bit a phone's private Wi-Fi address sets. */
export function privateMac(mac: string): boolean {
  return (Number.parseInt(mac.slice(0, 2), 16) & 0x02) !== 0;
}

/** Each wait before offline the screen offers, in minutes; the box's floor is one. */
export const WAITS = [1, 2, 3, 5, 10, 15] as const;
