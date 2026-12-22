// Which stretch of time the Box vitals graph shows, and which columns it loads for it
// (owner, 2026-12-22: "the view becomes a one stop shop, the pills for time become a
// preset for a window"). The window is held on the box's clock; the loaded grid is a
// window's worth either side of it, so a drag shows real columns before the next read, and
// its step is cut to the window's width, so zooming in reads finer columns.

import type { PlotBounds, PlotView } from "../components/plotView";

/** The browser's own one-second ring (hostVitals.ts). */
export const RING_MS = 3600_000;
/** The box keeps five-second samples this long, then one-minute buckets. */
const RAW_MS = 2 * 86_400_000;
/** How far back the graph can be dragged: the minute tier and the model-call record. */
export const HISTORY_MS = 30 * 86_400_000;
export const MIN_SPAN_MS = 2 * 60_000;
/** The widest window, and the most one read covers (the box's model-call reads cap here). */
export const MAX_SPAN_MS = 7 * 86_400_000;

/** The most columns, and the widest span, one read of the box's covers (api/ops.py). */
const MAX_COLUMNS = 400;
const MAX_READ_MS = 8 * 86_400_000;

/** About this many columns across the window: a column a few pixels wide on a phone. */
const COLUMNS = 120;

/** Column widths, in seconds, that land on whole minutes, hours and days. */
const STEPS_S = [
  1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200, 86_400,
];

/** The window: its width and its end on the box's clock, or null to follow now. */
export interface GraphWindow {
  spanMs: number;
  endMs: number | null;
}

/** The columns loaded: whole steps from `startMs` to `endMs`, or to the column holding now.
 *  `ring` when all of it is within the browser's one-second ring, which then needs no
 *  history read from the box. */
export interface Grid {
  startMs: number;
  stepMs: number;
  endMs: number | null;
  ring: boolean;
}

/** The finest column the record still holds at `atMs`: seconds in the ring, the box's
 *  five-second samples for two days, then its minute and hourly buckets. */
function finestStep(atMs: number, boxNow: number): number {
  const age = boxNow - atMs;
  if (age <= RING_MS) return 1000;
  // The box samples every five seconds plus the sample's own time, so five-second columns
  // would drop one now and then and draw it as a gap.
  if (age <= RAW_MS) return 10_000;
  if (age <= HISTORY_MS) return 60_000;
  return 3_600_000;
}

export function stepFor(spanMs: number, startMs: number, boxNow: number): number {
  const want = Math.max(spanMs / COLUMNS, finestStep(startMs, boxNow));
  const s = STEPS_S.find((x) => x * 1000 >= want) ?? (STEPS_S[STEPS_S.length - 1] as number);
  return s * 1000;
}

/** The end of the column that holds now. */
export function nowEnd(stepMs: number, boxNow: number): number {
  return (Math.floor(boxNow / stepMs) + 1) * stepMs;
}

export function gridEnd(grid: Grid, boxNow: number): number {
  return grid.endMs ?? nowEnd(grid.stepMs, boxNow);
}

export function gridColumns(grid: Grid, boxNow: number): number {
  return Math.max(1, Math.round((gridEnd(grid, boxNow) - grid.startMs) / grid.stepMs));
}

/** The columns to load for a window: it, and up to a window's width either side, within
 *  thirty days, now, and one read's widest span. */
export function planGrid(win: GraphWindow, boxNow: number): Grid {
  const span = win.spanMs;
  const visEnd = win.endMs ?? boxNow;
  const head = Math.max(0, Math.min(span, (MAX_SPAN_MS - span) / 2));
  const from = Math.max(boxNow - HISTORY_MS, visEnd - span - head);
  const stepMs = stepFor(span, from, boxNow);
  const startMs = Math.floor(from / stepMs) * stepMs;
  const to = visEnd + head;
  const endMs =
    win.endMs === null || to >= nowEnd(stepMs, boxNow) ? null : Math.ceil(to / stepMs) * stepMs;
  return { startMs, stepMs, endMs, ring: startMs >= boxNow - RING_MS };
}

/** Whether the loaded grid still serves the window: the same step it would be cut to now,
 *  the window inside it, a grid that follows now not grown past a few windows, and a ring
 *  grid still inside the ring. */
export function gridCovers(grid: Grid, win: GraphWindow, boxNow: number): boolean {
  if (planGrid(win, boxNow).stepMs !== grid.stepMs) return false;
  const visEnd = win.endMs ?? boxNow;
  const atLimit = grid.startMs <= boxNow - HISTORY_MS + grid.stepMs;
  if (visEnd - win.spanMs < grid.startMs && !atLimit) return false;
  if (visEnd > gridEnd(grid, boxNow)) return false;
  const cols = gridColumns(grid, boxNow);
  // The box cuts a read into at most MAX_COLUMNS buckets and MAX_READ_MS: past either, its
  // columns would no longer be the grid's.
  if (cols > MAX_COLUMNS || cols * grid.stepMs > MAX_READ_MS) return false;
  if (cols * grid.stepMs > 4 * win.spanMs + 2 * grid.stepMs) return false;
  return !(grid.ring && grid.startMs < boxNow - RING_MS);
}

/** The window in the grid's columns. Following now, it ends with the column holding now. */
export function toView(win: GraphWindow, grid: Grid, boxNow: number): PlotView {
  const end = win.endMs ?? nowEnd(grid.stepMs, boxNow);
  return {
    from: (end - win.spanMs - grid.startMs) / grid.stepMs,
    to: (end - grid.startMs) / grid.stepMs,
  };
}

/** A window from the plot's columns: one reaching the column that holds now follows now. */
export function fromView(v: PlotView, grid: Grid, boxNow: number): GraphWindow {
  const end = grid.startMs + v.to * grid.stepMs;
  const spanMs = (v.to - v.from) * grid.stepMs;
  return { spanMs, endMs: end >= nowEnd(grid.stepMs, boxNow) - grid.stepMs / 100 ? null : end };
}

export function viewBounds(grid: Grid, boxNow: number): PlotBounds {
  return {
    lo: (boxNow - HISTORY_MS - grid.startMs) / grid.stepMs,
    hi: (nowEnd(grid.stepMs, boxNow) - grid.startMs) / grid.stepMs,
    minSpan: MIN_SPAN_MS / grid.stepMs,
    maxSpan: MAX_SPAN_MS / grid.stepMs,
  };
}

/** A window's width as the pills name theirs: 15m, 2h, 3d; 1h 30m between. */
export function spanLabel(ms: number): string {
  const m = Math.round(ms / 60_000);
  if (m < 60) return `${m}m`;
  if (m < 48 * 60) {
    const h = Math.floor(m / 60);
    const rest = m - h * 60;
    return rest === 0 || h >= 6 ? `${Math.round(m / 60)}h` : `${h}h ${rest}m`;
  }
  return `${Math.round(m / 1440)}d`;
}

/** How often a grid's reads repeat: a window following now at its columns' pace, one
 *  dragged into the past rarely, since the past does not change. */
export function pollFor(grid: Grid): number {
  if (grid.endMs !== null) return 60_000;
  if (grid.stepMs <= 10_000) return 1000;
  if (grid.stepMs <= 30_000) return 2000;
  if (grid.stepMs <= 300_000) return 15_000;
  if (grid.stepMs <= 1_800_000) return 30_000;
  return 60_000;
}

export function gridKey(grid: Grid): string {
  return `${grid.startMs}|${grid.stepMs}|${grid.endMs ?? "now"}`;
}
