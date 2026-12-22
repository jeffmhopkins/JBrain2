// The part of a column plot on screen when it is zoomed: a window [from, to) in columns.
//
// Pure, so the gesture code in StackedGpuPlot only measures fingers and the arithmetic
// (keep the column under the fingers where it was, never past either end) is tested here.

export interface PlotView {
  from: number;
  to: number;
}

/** The narrowest window, in columns: past this a column is wider than a finger and a
 *  pinch has nothing more to show. */
export const MIN_SPAN = 8;

/** The window kept between MIN_SPAN and the whole plot and inside it, or null for the
 *  whole plot (the unzoomed default, so a range switch or a reset needs no window). */
export function clampView(view: PlotView | null, n: number): PlotView | null {
  if (view === null || n <= 0) return null;
  const span = Math.min(n, Math.max(Math.min(MIN_SPAN, n), view.to - view.from));
  if (span >= n) return null;
  const from = Math.min(n - span, Math.max(0, view.from));
  return { from, to: from + span };
}

/** A pinch: the window `scale` times as wide (under 1 zooms in), with the column that sat
 *  at `startAt` (0..1 across the plot) when the pinch began now at `at`, so the fingers
 *  both zoom and drag the graph the way a photo does. */
export function pinchView(
  start: PlotView | null,
  n: number,
  scale: number,
  startAt: number,
  at: number,
): PlotView | null {
  const s = start ?? { from: 0, to: n };
  const span0 = s.to - s.from;
  const anchor = s.from + startAt * span0;
  const span = Math.min(n, Math.max(Math.min(MIN_SPAN, n), span0 * scale));
  const from = anchor - at * span;
  return clampView({ from, to: from + span }, n);
}

/** A drag: the window moved by `dx` of the plot's width (a finger moving right shows
 *  earlier columns, as when dragging a page). */
export function panView(start: PlotView | null, n: number, dx: number): PlotView | null {
  if (start === null) return null;
  const shift = -dx * (start.to - start.from);
  return clampView({ from: start.from + shift, to: start.to + shift }, n);
}
