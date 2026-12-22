// The part of a column plot on screen: a window [from, to) in columns, which may reach past
// the columns drawn (the caller loads them once the gesture settles).
//
// Pure, so the gesture code in StackedGpuPlot only measures fingers and the arithmetic
// (keep the column under the fingers where it was, never past the limits) is tested here.

export interface PlotView {
  from: number;
  to: number;
}

/** How far the window may go, in columns: its ends and its narrowest and widest span. */
export interface PlotBounds {
  lo: number;
  hi: number;
  minSpan: number;
  maxSpan: number;
}

/** The window kept between its narrowest and widest span and inside the bounds. */
export function clampView(view: PlotView, b: PlotBounds): PlotView {
  const room = b.hi - b.lo;
  const span = Math.min(room, b.maxSpan, Math.max(b.minSpan, view.to - view.from));
  const from = Math.min(b.hi - span, Math.max(b.lo, view.from));
  return { from, to: from + span };
}

/** A pinch: the window `scale` times as wide (under 1 zooms in), with the column that sat
 *  at `startAt` (0..1 across the plot) when the pinch began now at `at`, so the fingers
 *  both zoom and drag the graph the way a photo does. */
export function pinchView(
  start: PlotView,
  b: PlotBounds,
  scale: number,
  startAt: number,
  at: number,
): PlotView {
  const span0 = start.to - start.from;
  const anchor = start.from + startAt * span0;
  const span = Math.min(b.maxSpan, Math.max(b.minSpan, span0 * scale));
  const from = anchor - at * span;
  return clampView({ from, to: from + span }, b);
}

/** A drag: the window moved by `dx` of the plot's width (a finger moving right shows
 *  earlier columns, as when dragging a page). */
export function panView(start: PlotView, b: PlotBounds, dx: number): PlotView {
  const shift = -dx * (start.to - start.from);
  return clampView({ from: start.from + shift, to: start.to + shift }, b);
}
