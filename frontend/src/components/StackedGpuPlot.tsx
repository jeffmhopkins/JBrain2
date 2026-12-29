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

import { type PointerEvent, type ReactNode, useState } from "react";

import { type PlotBounds, type PlotView, clampView } from "./plotView";
import { usePlotGestures } from "./usePlotGestures";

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

/** Chips closer than this (percent of the plot's height, about a chip's own height) are
 *  pushed apart so neither covers the other. */
const CHIP_GAP = 16;

/** Each chip's center, kept a chip's height apart and inside the plot. Spaced top down from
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
  const [pinned, setPinned] = useState<number | null>(null);
  const n = Math.max(columns.length, 1);
  const zoomable = onView !== undefined && view !== undefined && bounds !== undefined;
  const shownView = zoomable ? clampView(view, bounds) : { from: 0, to: n };
  const from = shownView.from;
  const span = shownView.to - shownView.from;

  const g = usePlotGestures({
    view: shownView,
    bounds: zoomable ? bounds : undefined,
    onView: zoomable ? onView : undefined,
    onSettle,
    onReset,
  });

  const pick = (clientX: number): void => {
    const f = g.frac(clientX);
    if (f === null) return;
    const at = Math.floor(from + f * span);
    setPinned(at >= 0 && at < columns.length ? at : null);
  };

  const down = (e: PointerEvent<HTMLDivElement>): void => {
    if (!zoomable) {
      pick(e.clientX);
      return;
    }
    // A finger moves the graph and never opens the column box (owner, 2026-12-22: "I don't
    // like the little info box that pops up when I touch it"); a mouse still hovers for it.
    if (e.pointerType !== "mouse") setPinned(null);
    g.down(e);
  };
  const move = (e: PointerEvent<HTMLDivElement>): void => {
    // A hovering mouse, or any pointer on a plot that cannot zoom, scrubs.
    if (!g.move(e) && (!zoomable || e.pointerType === "mouse")) pick(e.clientX);
  };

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
      ref={g.ref}
      className={`stacked-plot${drawn.length > 0 ? " with-lines" : ""}${chips.size > 0 ? " with-chips" : ""}${zoomable ? " zoomed" : ""}`}
      onPointerMove={move}
      onPointerDown={down}
      onPointerUp={(e) => g.up(e, false)}
      onPointerCancel={(e) => g.up(e, true)}
      onPointerLeave={(e) => {
        g.leave(e);
        if (e.pointerType === "mouse" && !g.busy()) setPinned(null);
      }}
      onLostPointerCapture={g.leave}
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
