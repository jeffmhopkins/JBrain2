// The GPU graph on Box vitals, colored by who used the box (docs/mocks/vitals-v2/, mock A).
//
// One column per bucket: its height is the GPU reading, its colored part split between the
// features whose calls held an on-box model in that bucket, and what no call accounts for (a
// load, an image render) left neutral. A GPU reading cannot be divided between concurrent
// calls honestly, so the split is by time held, which the screen says beside the legend.
// Scrubbing (hover, or a finger dragged across) pins a column and hands its index to the
// caller, which says what ran there.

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

const HEIGHT = 100;

export function StackedGpuPlot({
  columns,
  layers,
  showPeak,
  renderTip,
  label,
}: {
  columns: StackedColumn[];
  layers: StackedLayer[];
  showPeak: boolean;
  renderTip: (index: number) => ReactNode;
  label: string;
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
  return (
    <div
      ref={box}
      className="stacked-plot"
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
        <path className="rest" d={rest} />
        {layers.map((layer, k) => (
          <path key={layer.key} d={paths[k]} style={{ fill: layer.color }} />
        ))}
        {peak !== "" && <path className="peak" d={peak} />}
        <line className="base" x1={0} x2={n} y1={HEIGHT} y2={HEIGHT} />
        {shown !== null && (
          <line className="cross" x1={shown + 0.5} x2={shown + 0.5} y1={0} y2={HEIGHT} />
        )}
      </svg>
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
