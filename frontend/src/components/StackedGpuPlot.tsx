// The GPU graph on Box vitals, colored by who used the box (docs/mocks/vitals-v2/, mock A).
//
// One column per bucket: its height is the GPU reading, its colored part split between the
// features whose calls held an on-box model in that bucket, and what no call accounts for (a
// load, an image render) left neutral. A GPU reading cannot be divided between concurrent
// calls honestly, so the split is by time held, which the screen says beside the legend.
// Scrubbing (hover, or a finger dragged across) pins a column and hands its index to the
// caller, which says what ran there.
//
// The plot pans and zooms when the caller holds a window (owner, 2026-12-22): two fingers
// pinch it, one finger drags it left and right, and a double tap is the caller's reset. A
// finger never opens the column box; a mouse hovering does, and a press-drag pans. A
// trackpad pinch (ctrl + wheel) and a sideways wheel pinch and drag on a desktop. Vertical
// drags stay the page's (touch-action: pan-y), so the graph never traps the scroll.
//
// Lines can ride over the bars (the vitals screen's prefill and decode speeds), each on a
// scale the caller chose, with its newest value as a chip in a gutter at the right edge.
// The bars then dim, so the lines carry the eye and the colors still say who held the box.

import { type PointerEvent, type ReactNode, useEffect, useRef, useState } from "react";

import { type PlotBounds, type PlotView, clampView, panView, pinchView } from "./plotView";

export interface StackedColumn {
  /** The bucket's GPU reading (its average), or null where the box has none: a gap. */
  gpu: number | null;
  /** The bucket's highest reading, drawn as a faint line above a downsampled column. */
  peak: number | null;
  /** Percent of the GPU each feature accounts for, in the order `layers` lists them. */
  parts: number[];
}

export interface StackedLayer {
  key: string;
  color: string;
}

/** A line in the plot's own coordinates: x in columns, y in percent from the top. */
export interface PlotLine {
  key: string;
  /** Sets the stroke (and its chip's color) from the stylesheet. */
  className: string;
  d: string;
  /** Drawn dashed: a value still moving, like a call that is running. */
  live: string;
  /** The chip's text and height, or null for no chip. */
  chip: string | null;
  chipY: number | null;
}

const HEIGHT = 100;

/** How far a finger moves (px) before a touch is a drag rather than a tap. */
const TAP_SLOP = 6;

/** Two taps this close together (ms, px) are a double tap: back to the whole range. */
const DOUBLE_TAP_MS = 300;
const DOUBLE_TAP_PX = 30;

/** A wheel quiet this long (ms) has stopped turning. */
const WHEEL_SETTLE_MS = 200;

/** Chips closer than this (percent of the plot's height, about a chip's own height) are
 *  pushed apart so neither covers the other. */
const CHIP_GAP = 16;

/** Each chip's centre, kept a chip's height apart and inside the plot. Spaced top down from
 *  the plot's first chip slot, then the stack is lifted as one if it runs off the bottom,
 *  so the clamp never squeezes two chips back together. */
export function chipTops(lines: PlotLine[]): Map<string, number> {
  const lo = CHIP_GAP / 2;
  const hi = 100 - CHIP_GAP / 2;
  const placed = lines
    .filter((l) => l.chip !== null && l.chipY !== null)
    .map((l) => ({ key: l.key, y: Math.min(hi, Math.max(lo, l.chipY as number)) }))
    .sort((a, b) => a.y - b.y);
  placed.forEach((p, i) => {
    const prev = placed[i - 1];
    if (prev !== undefined && p.y - prev.y < CHIP_GAP) p.y = prev.y + CHIP_GAP;
  });
  const over = (placed[placed.length - 1]?.y ?? hi) - hi;
  if (over > 0) for (const p of placed) p.y = Math.max(lo, p.y - over);
  return new Map(placed.map((p) => [p.key, p.y]));
}

export function StackedGpuPlot({
  columns,
  layers,
  showPeak,
  renderTip,
  label,
  lines = [],
  view,
  bounds,
  onView,
  onSettle,
  onReset,
  showChips = true,
}: {
  columns: StackedColumn[];
  layers: StackedLayer[];
  showPeak: boolean;
  renderTip: (index: number) => ReactNode;
  label: string;
  lines?: PlotLine[];
  /** The window on screen in columns; it may reach past the columns drawn. All of them
   *  when absent. */
  view?: PlotView | undefined;
  /** How far the window may be pinched and dragged. */
  bounds?: PlotBounds | undefined;
  /** Given, the plot can be pinched and dragged; it reports the window each move asks for. */
  onView?: ((view: PlotView) => void) | undefined;
  /** The fingers lifted (or a wheel turn ended): the window is where the owner left it. */
  onSettle?: (() => void) | undefined;
  /** A double tap. */
  onReset?: (() => void) | undefined;
  /** The chips are the newest values: off while the window is away from now. Their gutter
   *  stays, so the plot does not change width as it is dragged. */
  showChips?: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  const n = Math.max(columns.length, 1);
  const zoomable = onView !== undefined && view !== undefined && bounds !== undefined;
  const shownView = zoomable ? clampView(view, bounds) : { from: 0, to: n };
  const from = shownView.from;
  const span = shownView.to - shownView.from;

  // Fingers down now, by pointer id, at their latest x; and the gesture they began, measured
  // from where it started so a long drag does not gather rounding.
  const fingers = useRef(new Map<number, number>());
  const gesture = useRef<
    | { kind: "drag"; x: number; start: PlotView; moved: boolean }
    | { kind: "pinch"; gap: number; at: number; start: PlotView }
    | null
  >(null);
  const lastTap = useRef({ at: 0, x: 0 });

  const frac = (clientX: number): number | null => {
    const rect = box.current?.getBoundingClientRect();
    if (rect === undefined || rect.width === 0) return null;
    return (clientX - rect.left) / rect.width;
  };
  const pick = (clientX: number): void => {
    const f = frac(clientX);
    if (f === null) return;
    const at = Math.floor(from + f * span);
    setPinned(at >= 0 && at < columns.length ? at : null);
  };
  const width = (): number => box.current?.getBoundingClientRect().width ?? 0;
  const pinchOf = (): { gap: number; at: number } | null => {
    const [a, b] = [...fingers.current.values()];
    if (a === undefined || b === undefined) return null;
    const at = frac((a + b) / 2);
    return at === null ? null : { gap: Math.max(Math.abs(a - b), 1), at };
  };

  const down = (e: PointerEvent<HTMLDivElement>): void => {
    if (!zoomable) {
      pick(e.clientX);
      return;
    }
    // A finger moves the graph and never opens the column box (owner, 2026-12-22: "I don't
    // like the little info box that pops up when I touch it"); a mouse still hovers for it.
    if (e.pointerType !== "mouse") setPinned(null);
    // A third finger or a palm during a pinch is ignored: the pinch is measured between two.
    if (fingers.current.size >= 2) return;
    fingers.current.set(e.pointerId, e.clientX);
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const p = fingers.current.size === 2 ? pinchOf() : null;
    gesture.current =
      p !== null
        ? { kind: "pinch", ...p, start: shownView }
        : { kind: "drag", x: e.clientX, start: shownView, moved: false };
  };
  const move = (e: PointerEvent<HTMLDivElement>): void => {
    const g = gesture.current;
    if (!zoomable || !fingers.current.has(e.pointerId)) {
      // A hovering mouse, or any pointer on a plot that cannot zoom, scrubs.
      if (!zoomable || e.pointerType === "mouse") pick(e.clientX);
      return;
    }
    fingers.current.set(e.pointerId, e.clientX);
    if (g?.kind === "pinch") {
      const p = pinchOf();
      if (p !== null) onView(pinchView(g.start, bounds, g.gap / p.gap, g.at, p.at));
      return;
    }
    if (g?.kind !== "drag") return;
    if (Math.abs(e.clientX - g.x) > TAP_SLOP) g.moved = true;
    const w = width();
    if (g.moved && w > 0) onView(panView(g.start, bounds, (e.clientX - g.x) / w));
  };
  const up = (e: PointerEvent<HTMLDivElement>, cancelled: boolean): void => {
    if (!fingers.current.delete(e.pointerId)) return;
    const g = gesture.current;
    if (fingers.current.size > 0) {
      // One finger of a pinch lifted: the other carries on as a drag from where it is.
      const [[, x] = [0, 0]] = [...fingers.current.entries()];
      gesture.current = { kind: "drag", x, start: shownView, moved: true };
      return;
    }
    gesture.current = null;
    onSettle?.();
    if (cancelled || g?.kind !== "drag" || g.moved) return;
    const prev = lastTap.current;
    if (e.timeStamp - prev.at < DOUBLE_TAP_MS && Math.abs(e.clientX - prev.x) < DOUBLE_TAP_PX) {
      lastTap.current = { at: 0, x: 0 };
      onReset?.();
      return;
    }
    lastTap.current = { at: e.timeStamp, x: e.clientX };
  };

  // A wheel listener has to be registered by hand to be allowed to cancel the page's own
  // scroll (React's is passive). Only a pinch (ctrl) or a sideways scroll is taken: a plain
  // vertical wheel scrolls the page past the graph as it always did.
  const latest = useRef({ view: shownView, bounds, onView, onSettle, frac });
  latest.current = { view: shownView, bounds, onView, onSettle, frac };
  useEffect(() => {
    const el = box.current;
    if (el === null) return;
    let settle: ReturnType<typeof setTimeout> | null = null;
    const wheel = (e: WheelEvent): void => {
      const { view: v, bounds: b, onView: set, frac: at } = latest.current;
      if (set === undefined || b === undefined) return;
      const f = at(e.clientX) ?? 0.5;
      if (e.ctrlKey) set(pinchView(v, b, Math.exp(e.deltaY / 100), f, f));
      else if (Math.abs(e.deltaX) > Math.abs(e.deltaY))
        set(panView(v, b, -e.deltaX / Math.max(el.getBoundingClientRect().width, 1)));
      else return;
      e.preventDefault();
      // A wheel has no lift-off: it has settled once it stops turning.
      if (settle !== null) clearTimeout(settle);
      settle = setTimeout(() => latest.current.onSettle?.(), WHEEL_SETTLE_MS);
    };
    // pan-y leaves vertical panning to the browser whatever the finger count, so a pinch
    // whose midpoint drifts up or down could become a page scroll and cancel the pinch.
    const touch = (e: TouchEvent): void => {
      if (latest.current.onView !== undefined && e.touches.length >= 2) e.preventDefault();
    };
    el.addEventListener("wheel", wheel, { passive: false });
    el.addEventListener("touchmove", touch, { passive: false });
    return () => {
      if (settle !== null) clearTimeout(settle);
      el.removeEventListener("wheel", wheel);
      el.removeEventListener("touchmove", touch);
    };
  }, []);

  const paths = layers.map(() => "");
  let rest = "";
  let peak = "";
  let lastPeak = -2;
  columns.forEach((col, i) => {
    if (col.gpu === null) return;
    let base = HEIGHT;
    col.parts.forEach((part, k) => {
      if (part <= 0) return;
      const h = Math.min(part, base);
      paths[k] += `M${i},${base}h1v${-h}h-1Z`;
      base -= h;
    });
    const left = HEIGHT - col.gpu;
    if (base > left) rest += `M${i},${base}h1V${left}h-1Z`;
    if (showPeak && col.peak !== null) {
      // A column with no reading breaks the line rather than bridging the gap.
      peak += `${lastPeak === i - 1 ? "L" : "M"}${i + 0.5},${HEIGHT - col.peak}`;
      lastPeak = i;
    }
  });

  // A column pinned before the columns were reloaded is dropped, and one panned out of the
  // window is let go rather than pointing off the plot.
  const shown =
    pinned !== null && pinned < columns.length && pinned + 1 > from && pinned < from + span
      ? pinned
      : null;
  const tipLeft = shown === null ? 0 : ((shown + 0.5 - from) / span) * 100;
  const drawn = lines.filter((l) => l.d !== "" || l.live !== "");
  const chips = chipTops(drawn);
  return (
    <div
      ref={box}
      className={`stacked-plot${drawn.length > 0 ? " with-lines" : ""}${chips.size > 0 ? " with-chips" : ""}${zoomable ? " zoomed" : ""}`}
      onPointerMove={move}
      onPointerDown={down}
      onPointerUp={(e) => up(e, false)}
      onPointerCancel={(e) => up(e, true)}
      onPointerLeave={(e) => {
        if (e.pointerType === "mouse" && gesture.current === null) setPinned(null);
      }}
    >
      <svg
        viewBox={`${from} 0 ${span} ${HEIGHT}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={label}
      >
        {[25, 50, 75].map((g) => (
          <line key={g} className="grid" x1={from} x2={from + span} y1={g} y2={g} />
        ))}
        <g className="bars">
          <path className="rest" d={rest} />
          {layers.map((layer, k) => (
            <path key={layer.key} d={paths[k]} style={{ fill: layer.color }} />
          ))}
        </g>
        {peak !== "" && <path className="peak" d={peak} />}
        <line className="base" x1={from} x2={from + span} y1={HEIGHT} y2={HEIGHT} />
        {/* Every casing under every line first, so a crossing never cuts the line beneath. */}
        {drawn.map((l) => (
          <path key={`${l.key}-casing`} className="line-casing" d={l.d + l.live} />
        ))}
        {drawn.map((l) => (
          <g key={l.key} className={`plot-line ${l.className}`}>
            <path d={l.d} />
            <path className="live-under" d={l.live} />
            <path className="live" d={l.live} />
          </g>
        ))}
        {shown !== null && (
          <line className="cross" x1={shown + 0.5} x2={shown + 0.5} y1={0} y2={HEIGHT} />
        )}
      </svg>
      {drawn.map((l) => {
        const top = chips.get(l.key);
        return top === undefined || !showChips ? null : (
          <span key={l.key} className={`plot-chip ${l.className}`} style={{ top: `${top}%` }}>
            {l.chip}
          </span>
        );
      })}
      {shown !== null && (
        <output
          className={`stacked-tip${tipLeft > 55 ? " flip" : ""}`}
          style={{ left: `${tipLeft}%` }}
        >
          {renderTip(shown)}
        </output>
      )}
    </div>
  );
}
