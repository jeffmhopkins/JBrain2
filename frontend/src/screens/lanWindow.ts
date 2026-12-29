// Which stretch of time the watched devices' lanes show (owner, 2026-12-29: "on both of these
// graphs they should be zoomable with the pinch zoom type gestures and Panable"). The *24 h* and
// *7 days* buttons are presets; a pinch or a drag leaves them for a window of its own, held in
// epoch milliseconds so plotView's arithmetic works on it directly. A device's day lanes share
// one time-of-day window: the top lane's, each lane below it the same clock times a day earlier.

import type { PlotBounds, PlotView } from "../components/plotView";
import { DAY, MINUTE, daysBefore, localMidnight } from "./lanTime";
import type { GraphWindow } from "./vitalsWindow";

export type { GraphWindow };

export type LaneRange = "24h" | "7d";

/** The narrowest window: a few checks either side of a coming or going. */
export const MIN_SPAN = 15 * MINUTE;
/** How far back the overview reaches: what its widest read (`range=7d`) holds. */
export const OVERVIEW_HISTORY = 7 * DAY;
/** How far back a device's stretches are kept to read (`/spans?since=`, api/lan_devices.py). */
export const DEVICE_HISTORY = 31 * DAY;
/** A window ending this close to now follows now. */
const NOW_SLACK = 1000;

/** The overview's window, its share's start and the preset it is, if any. */
export interface OverviewSpan {
  from: number;
  to: number;
  /** Where the share starts: the preset's 24 hours or 7 days, else the window's start. */
  shareFrom: number;
  /** The window follows now: the axis ends with "now". */
  following: boolean;
}

/** The preset's window: the last 24 hours, or the last seven days from midnight. */
export function presetFrom(range: LaneRange, now: number): number {
  return range === "24h" ? now - DAY : daysBefore(now, 6);
}

export function overviewSpan(win: GraphWindow | null, range: LaneRange, now: number): OverviewSpan {
  if (win === null) {
    // The share is over the last 24 hours or 7 days, as the box counts them, whatever the axis.
    const shareFrom = range === "24h" ? now - DAY : now - 7 * DAY;
    return { from: presetFrom(range, now), to: now, shareFrom, following: true };
  }
  const to = win.endMs ?? now;
  const from = to - win.spanMs;
  return { from, to, shareFrom: from, following: win.endMs === null };
}

export function overviewBounds(now: number): PlotBounds {
  return { lo: now - OVERVIEW_HISTORY, hi: now, minSpan: MIN_SPAN, maxSpan: OVERVIEW_HISTORY };
}

/** A window from the plot's: one reaching now follows it. */
export function overviewWindow(v: PlotView, now: number): GraphWindow {
  return { spanMs: v.to - v.from, endMs: v.to >= now - NOW_SLACK ? null : v.to };
}

/** Which read the overview needs: a week once the window reaches back past a day. */
export function readRange(range: LaneRange, win: GraphWindow | null, now: number): LaneRange {
  if (range === "7d" || win === null) return range;
  return (win.endMs ?? now) - win.spanMs < now - DAY ? "7d" : "24h";
}

/** Tick spacings, in minutes, on whole parts of the clock. */
const STEPS_MIN = [5, 10, 15, 30, 60, 120, 180, 360, 720];
/** About this many labels fit across a phone's lane. */
const MAX_TICKS = 4;

/** The tick spacing for a window, in minutes; null past two days, where the axis names days. */
export function tickStep(spanMs: number): number | null {
  if (spanMs > 2 * DAY) return null;
  const span = spanMs / MINUTE;
  return STEPS_MIN.find((s) => span / s <= MAX_TICKS) ?? 720;
}

/** A device's day lanes: the top lane's window. Today midnight to midnight is the preset. */
export function dayWindow(win: PlotView | null, now: number): PlotView {
  return win ?? { from: daysBefore(now, 0), to: daysBefore(now, -1) };
}

/** `t` moved `k` calendar days earlier, at the same clock time (DST-safe). */
function daysEarlier(t: number, k: number): number {
  const d = new Date(t);
  d.setDate(d.getDate() - k);
  return d.getTime();
}

/** Lane `k`'s window: the top lane's clock times, `k` days earlier. */
export function laneWindow(top: PlotView, k: number): PlotView {
  return { from: daysEarlier(top.from, k), to: daysEarlier(top.to, k) };
}

/** How many days before today the window's middle falls: 0 today, 1 yesterday. */
export function daysAgo(w: PlotView, now: number): number {
  const mid = localMidnight((w.from + w.to) / 2);
  return Math.round((localMidnight(now) - mid) / DAY);
}

/** The top lane may go back until the bottom lane reaches the oldest stretch kept, and on to
 *  the end of today; a lane is at most a day wide. */
export function dayBounds(now: number, lanes: number): PlotBounds {
  return {
    lo: now - DEVICE_HISTORY + (lanes - 1) * DAY,
    hi: daysBefore(now, -1),
    minSpan: MIN_SPAN,
    maxSpan: DAY,
  };
}

/** Where a device's stretches must be read from for its lanes and its week's share. */
export function spansSince(top: PlotView, now: number, lanes: number): number {
  const oldest = localMidnight(laneWindow(top, lanes - 1).from);
  return Math.max(now - DEVICE_HISTORY, Math.min(now - 7 * DAY, oldest));
}

/** The names of the devices whose watch began after `from`, for the share's hint. */
export function lateNames(
  devices: { name: string; created: number }[],
  from: number,
  now: number,
): string[] {
  return devices.filter((d) => d.created > from && d.created < now).map((d) => d.name);
}

function andList(names: string[]): string {
  if (names.length <= 1) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** What the overview's share is taken over: the preset's range or the window, and for a
 *  device watched for less of it, only since then (a phone added nine hours ago and on the
 *  whole time reads 99%, which is of those nine hours, not of the day). */
export function shareHint(range: LaneRange, windowed: boolean, late: string[]): string {
  const over = windowed
    ? "the time shown"
    : range === "24h"
      ? "the last 24 hours"
      : "the last 7 days";
  if (late.length === 0) return `The share is over ${over}.`;
  const it = late.length === 1 ? "it" : "them";
  return `The share is over ${over}; for ${andList(late)}, since you started watching ${it}.`;
}
