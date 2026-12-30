// Band-chart arithmetic for Trends (option A, mocks/food-tracker/trends-graphs): days cut into
// buckets whose size grows as the window widens, each bucket's low, high, middle half and mean, and
// the curves drawn through them. Pure, so the tests hold it; the components only draw.

/** A window over day indexes: `a` inclusive, `b` exclusive, fractional while panning. */
export interface Window {
  a: number;
  b: number;
}

export interface Bucket {
  /** First day index in the bucket, and one past its last. */
  s: number;
  e: number;
  min: number;
  max: number;
  q1: number;
  q3: number;
  avg: number;
  n: number;
  /** Under a week, the trailing week's mean the band is drawn around (withTrail). */
  trail?: number;
}

/** Bucket sizes in days, smallest first: a bucket never gets thinner than `minPx` on screen. */
export const BUCKET_STEPS = [1, 2, 3, 7, 14, 30] as const;

export function bucketDays(spanDays: number, plotPx: number, minPx: number): number {
  const perDay = plotPx / Math.max(1, spanDays);
  return BUCKET_STEPS.find((s) => s * perDay >= minPx) ?? 30;
}

export interface Summary {
  min: number;
  max: number;
  q1: number;
  q3: number;
  avg: number;
  n: number;
}

export function summarize(values: ReadonlyArray<number | null | undefined>): Summary | null {
  const v = values
    .filter((x): x is number => x != null && Number.isFinite(x))
    .sort((p, q) => p - q);
  if (!v.length) return null;
  const at = (f: number) => v[Math.min(v.length - 1, Math.round(f * (v.length - 1)))] as number;
  return {
    min: v[0] as number,
    max: v[v.length - 1] as number,
    q1: at(0.25),
    q3: at(0.75),
    avg: v.reduce((s, x) => s + x, 0) / v.length,
    n: v.length,
  };
}

/** The buckets covering `w`, plus one either side so a curve runs off the edge instead of
 *  stopping short of it. Buckets align to multiples of `size` from day 0, so panning slides
 *  them rather than re-cutting them. Empty buckets are left out. */
export function buckets(
  values: ReadonlyArray<number | null | undefined>,
  w: Window,
  size: number,
): Bucket[] {
  const out: Bucket[] = [];
  const n = values.length;
  const first = Math.max(0, Math.floor(w.a / size) * size - size);
  for (let s = first; s < Math.min(n, w.b + size); s += size) {
    const e = Math.min(n, s + size);
    const st = summarize(values.slice(s, e));
    if (st) out.push({ s, e, ...st });
  }
  return out;
}

/** Under a week a bucket holds too few readings for a band (one day's low and high are one
 *  number), so there the band is the trailing week's spread, ending at the bucket's last day. The
 *  line stays the bucket's own mean: zoomed in to days, it runs through each day's own reading
 *  (owner, 2026-12-28: "make sure the trends page ends up having full resolution"), and the
 *  trailing week's mean is kept as `trail` for the readout. A week and wider use the bucket's own
 *  readings for both. */
export const TRAIL_DAYS = 7;

export function withTrail(
  bs: Bucket[],
  values: ReadonlyArray<number | null | undefined>,
): Bucket[] {
  return bs.map((b) => {
    if (b.e - b.s >= TRAIL_DAYS) return b;
    const t = summarize(values.slice(Math.max(0, b.e - TRAIL_DAYS), b.e));
    return t ? { ...b, min: t.min, max: t.max, q1: t.q1, q3: t.q3, trail: t.avg } : b;
  });
}

/** Keeps a window inside [0, n] and at least `minSpan` wide, preserving its width when it
 *  hits an edge so a pan stops instead of squashing. */
export function clampWindow(w: Window, n: number, minSpan: number): Window {
  const span = Math.min(n, Math.max(Math.min(minSpan, n), w.b - w.a));
  const a = Math.max(0, Math.min(n - span, w.a));
  return { a, b: a + span };
}

/** A window `factor` times as wide, keeping the day at `anchor` (0..1 across) under the finger. */
export function zoomWindow(
  w: Window,
  factor: number,
  anchor: number,
  n: number,
  minSpan: number,
): Window {
  const span = Math.min(n, Math.max(minSpan, (w.b - w.a) * factor));
  const at = w.a + anchor * (w.b - w.a);
  return clampWindow({ a: at - anchor * span, b: at - anchor * span + span }, n, minSpan);
}

/** Three or four round values between `lo` and `hi` for grid lines. */
export function niceTicks(lo: number, hi: number, count = 3): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / count;
  const p = 10 ** Math.floor(Math.log10(raw));
  const f = raw / p;
  const step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * p;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) {
    out.push(Math.round(v / step) * step);
  }
  return out;
}

export type Pt = readonly [number, number];

/** A smooth curve through the points, so a band of weekly means reads as a flow rather than a
 *  staircase. Each point's tangent is its neighbors' slope over x, and each segment's control
 *  points sit a third of the way in from its ends, so a curve never runs back past a point however
 *  unevenly the points are spaced. On even spacing this is the Catmull-Rom curve it always was;
 *  the plain Catmull-Rom it replaced curled back on itself at both ends of a long gap, as the heart
 *  line did over an hour without readings (owner, 2026-12-29). `join` continues an open path. */
export function smoothPath(pts: ReadonlyArray<Pt>, join = false): string {
  if (!pts.length) return "";
  const f = (v: number) => v.toFixed(1);
  const slope = (a: Pt, b: Pt) => (b[0] === a[0] ? 0 : (b[1] - a[1]) / (b[0] - a[0]));
  // At an end, half the one-sided slope: the end point counted as its own neighbor, as before.
  const tangent = (i: number) =>
    slope((pts[i - 1] ?? pts[i]) as Pt, (pts[i + 1] ?? pts[i]) as Pt) *
    (i === 0 || i === pts.length - 1 ? 0.5 : 1);
  const [x0, y0] = pts[0] as Pt;
  let d = `${join ? "L" : "M"}${f(x0)},${f(y0)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p1 = pts[i] as Pt;
    const p2 = pts[i + 1] as Pt;
    const third = (p2[0] - p1[0]) / 3;
    d += `C${f(p1[0] + third)},${f(p1[1] + tangent(i) * third)} ${f(p2[0] - third)},${f(
      p2[1] - tangent(i + 1) * third,
    )} ${f(p2[0])},${f(p2[1])}`;
  }
  return d;
}

/** How long a heart line may go without a reading before it breaks: the watch sends one a minute
 *  while worn, so a longer silence is the watch off the wrist, not a rate to draw across. */
export const HEART_GAP_MIN = 15;

/** The readings cut into runs at each silence longer than `gap` minutes, each drawn on its own. */
export function runs<T extends { m: number }>(pts: readonly T[], gap = HEART_GAP_MIN): T[][] {
  const out: T[][] = [];
  for (const p of pts) {
    const run = out.at(-1);
    const prev = run?.at(-1);
    if (run && prev && p.m - prev.m <= gap) run.push(p);
    else out.push([p]);
  }
  return out;
}

/** A broken line and the fill under it, one subpath per run, closed down to `base`: nothing
 *  bridges a gap, and a lone reading is a dot (the line's round cap). */
export function runPaths(
  lines: ReadonlyArray<ReadonlyArray<Pt>>,
  base: number,
): {
  line: string;
  area: string;
} {
  let line = "";
  let area = "";
  for (const run of lines) {
    const first = run[0];
    const last = run.at(-1);
    if (!first || !last) continue;
    if (run.length === 1) {
      line += `M${first[0].toFixed(1)},${first[1].toFixed(1)}h0.1`;
      continue;
    }
    const d = smoothPath(run);
    line += d;
    area += `${d}L${last[0].toFixed(1)},${base}L${first[0].toFixed(1)},${base}Z`;
  }
  return { line, area };
}

/** A closed band between two curves sharing their x positions. */
export function bandPath(top: ReadonlyArray<Pt>, bottom: ReadonlyArray<Pt>): string {
  if (!top.length) return "";
  return `${smoothPath(top)}${smoothPath([...bottom].reverse(), true)}Z`;
}

/** Where day labels go for a window: every day, every other, each Monday, each other Monday,
 *  or each month's first, whichever is the densest that leaves `minGapPx` between labels.
 *  `dateOf` maps a day index to its local date. */
export function dayTicks(
  w: Window,
  plotPx: number,
  dateOf: (i: number) => Date,
  minGapPx = 44,
): Array<{ i: number; month: boolean }> {
  const perDay = plotPx / Math.max(1, w.b - w.a);
  const every = [1, 2, 7, 14, 30, 61, 91].find((s) => s * perDay >= minGapPx) ?? 91;
  const out: Array<{ i: number; month: boolean }> = [];
  for (let i = Math.ceil(w.a); i < w.b; i++) {
    const d = dateOf(i);
    let keep: boolean;
    if (every >= 30) {
      const months = Math.round(every / 30);
      keep = d.getDate() === 1 && d.getMonth() % months === 0;
    } else if (every >= 7) {
      keep = d.getDay() === 1 && (every === 7 || Math.floor(i / 7) % 2 === 0);
    } else {
      keep = i % every === 0;
    }
    if (keep) out.push({ i, month: every >= 30 });
  }
  return out;
}
