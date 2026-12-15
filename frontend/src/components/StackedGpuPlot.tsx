// The GPU graph on Box vitals, colored by who used the box (docs/mocks/vitals-v2/, mock A).
//
// One column per bucket: its height is the GPU reading, its colored part split between the
// features whose calls held an on-box model in that bucket, and what no call accounts for (a
// load, an image render) left neutral. A GPU reading cannot be divided between concurrent
// calls honestly, so the split is by time held, which the screen says beside the legend.
// Scrubbing (hover, or a finger dragged across) pins a column and hands its index to the
// caller, which says what ran there.
//
// Lines can ride over the bars (the vitals screen's prefill and decode speeds), each on a
// scale the caller chose, with its newest value as a chip in a gutter at the right edge.
// The bars then dim, so the lines carry the eye and the colors still say who held the box.

import { type ReactNode, useRef, useState } from "react";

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
 *  pushed apart around their midpoint so neither covers the other. */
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
}: {
  columns: StackedColumn[];
  layers: StackedLayer[];
  showPeak: boolean;
  renderTip: (index: number) => ReactNode;
  label: string;
  lines?: PlotLine[];
}) {
  const box = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  const n = Math.max(columns.length, 1);

  const pick = (clientX: number): void => {
    const rect = box.current?.getBoundingClientRect();
    if (rect === undefined || rect.width === 0) return;
    const at = Math.floor(((clientX - rect.left) / rect.width) * n);
    setPinned(Math.min(n - 1, Math.max(0, at)));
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

  // A column pinned on a wider range is dropped when the range has fewer columns.
  const shown = pinned !== null && pinned < columns.length ? pinned : null;
  const tipLeft = shown === null ? 0 : ((shown + 0.5) / n) * 100;
  const drawn = lines.filter((l) => l.d !== "" || l.live !== "");
  const chips = chipTops(drawn);
  return (
    <div
      ref={box}
      className={`stacked-plot${drawn.length > 0 ? " with-lines" : ""}${chips.size > 0 ? " with-chips" : ""}`}
      onPointerMove={(e) => pick(e.clientX)}
      onPointerDown={(e) => pick(e.clientX)}
      onPointerLeave={(e) => {
        if (e.pointerType === "mouse") setPinned(null);
      }}
    >
      <svg viewBox={`0 0 ${n} ${HEIGHT}`} preserveAspectRatio="none" role="img" aria-label={label}>
        {[25, 50, 75].map((g) => (
          <line key={g} className="grid" x1={0} x2={n} y1={g} y2={g} />
        ))}
        <g className="bars">
          <path className="rest" d={rest} />
          {layers.map((layer, k) => (
            <path key={layer.key} d={paths[k]} style={{ fill: layer.color }} />
          ))}
        </g>
        {peak !== "" && <path className="peak" d={peak} />}
        <line className="base" x1={0} x2={n} y1={HEIGHT} y2={HEIGHT} />
        {/* Every casing under every line first, so a crossing never cuts the line beneath. */}
        {drawn.map((l) => (
          <path key={`${l.key}-casing`} className="line-casing" d={l.d + l.live} />
        ))}
        {drawn.map((l) => (
          <g key={l.key} className={`plot-line ${l.className}`}>
            <path d={l.d} />
            <path className="live" d={l.live} />
          </g>
        ))}
        {shown !== null && (
          <line className="cross" x1={shown + 0.5} x2={shown + 0.5} y1={0} y2={HEIGHT} />
        )}
      </svg>
      {drawn.map((l) => {
        const top = chips.get(l.key);
        return top === undefined ? null : (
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
