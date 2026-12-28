// One Trends row as option A draws it (mocks/food-tracker/trends-graphs, owner's pick 2026-12-27):
// a glowing average line inside a soft low-to-high band, the middle half shaded deeper. The window
// decides the bucket: a day each when zoomed in (then the band is the trailing week's spread and
// the real readings show as dots), up to a month each at a year. Calories add burned as a dashed
// line, the gap shaded green where more was burned and rose where more was eaten. Zoomed in past
// `fineBelow` days, a row given its readings (`fine`) draws them where they fell in the day, by
// the hour: heart rate's minute line, each weigh-in (owner, 2026-12-28: "make sure the trends
// page ends up having full resolution"). Drawn as an SVG at the element's own width so text never
// scales.

import { useId, useMemo } from "react";
import {
  type Bucket,
  type Pt,
  TRAIL_DAYS,
  bandPath,
  bucketDays,
  buckets,
  dayTicks,
  niceTicks,
  smoothPath,
  withTrail,
} from "./bands";
import { type WindowControl, useEasedRange, useGestures, useWidth } from "./chartWindow";
import { clockTime, shortClock } from "./format";

export type Tone = "steel" | "amber" | "violet" | "rose";

const L = 34;
const R = 8;
const T = 30;
const B = 20;
const MIN_BUCKET_PX = 5;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export interface BandChartProps {
  label: string;
  tone: Tone;
  /** One value a day, index 0 the span's first day; null where there is none. */
  values: ReadonlyArray<number | null>;
  dateOf: (i: number) => Date;
  ctl: WindowControl;
  cursor: number | null;
  onCursor: (i: number | null) => void;
  height: number;
  /** The readout's number. */
  fmt: (v: number) => string;
  /** The y axis's label for a tick; compact thousands by default. */
  yfmt?: ((v: number) => string) | undefined;
  /** Calories burned under calories eaten: a dashed line, and the gap between the two shaded. */
  burned?: ReadonlyArray<number | null> | undefined;
  /** The last day is still happening (it pulses). */
  live?: boolean | undefined;
  /** At a window this many days wide or narrower the axis reads hours and `fine` is drawn. */
  fineBelow?: number | undefined;
  /** Readings where they fell: `x` is the day's index plus how far through its local day.
   *  `dots` marks each one and keeps the band (weigh-ins); without, they are one line over a
   *  shaded area in place of the band (heart rate's minutes). */
  fine?: { pts: ReadonlyArray<FinePt>; dots?: boolean } | undefined;
}

export interface FinePt {
  x: number;
  v: number;
}

/** A gap wider than this between two readings breaks the line: the watch was off. */
const FINE_GAP_MIN = 10;

/** Day `i`'s local midnight and the next, from its noon (`dateOf`), so a DST day is 23 or 25 h. */
function dayEnds(dateOf: (i: number) => Date, i: number): [number, number] {
  const d = dateOf(i);
  return [
    new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(),
    new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1).getTime(),
  ];
}

/** Where `t` falls on the day axis: the index of day `i` plus how far through it. */
export function fineX(i: number, t: number, dateOf: (i: number) => Date): number {
  const [t0, t1] = dayEnds(dateOf, i);
  return i + (t - t0) / (t1 - t0);
}

function timeAt(x: number, dateOf: (i: number) => Date): Date {
  const i = Math.floor(x);
  const [t0, t1] = dayEnds(dateOf, i);
  return new Date(t0 + (x - i) * (t1 - t0));
}

const HOUR_STEPS = [1, 2, 3, 6, 12] as const;

/** The readings from `lo` to `hi`, found by halving: `pts` is sorted by x and can hold a year of
 *  minutes, and this runs on every frame of a pan. */
export function between(pts: ReadonlyArray<FinePt>, lo: number, hi: number): FinePt[] {
  // The first index whose x is past `x` (or, `inclusive` false, at or past it).
  const cut = (x: number, inclusive: boolean) => {
    let a = 0;
    let b = pts.length;
    while (a < b) {
      const m = (a + b) >> 1;
      const at = pts[m]?.x ?? 0;
      if (at < x || (inclusive && at === x)) a = m + 1;
      else b = m;
    }
    return a;
  };
  return pts.slice(cut(lo, false), cut(hi, true));
}

export function compact(v: number): string {
  if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(v % 1000 ? 1 : 0)}k`;
  return `${Math.round(v * 10) / 10}`;
}

function bucketLabel(b: Bucket, dateOf: (i: number) => Date): string {
  const d = (i: number) => {
    const t = dateOf(i);
    return `${MONTHS[t.getMonth()]} ${t.getDate()}`;
  };
  return b.e - b.s <= 1 ? d(b.s) : `${d(b.s)} – ${d(b.e - 1)}`;
}

export function BandChart(p: BandChartProps) {
  const { ctl, values, burned, height: H } = p;
  const uid = useId().replace(/:/g, "");
  const [box, width] = useWidth<HTMLDivElement>();
  const plotW = Math.max(1, width - L - R);
  const touch = useGestures({
    ctl,
    insetLeft: L,
    insetRight: R,
    cursor: p.cursor,
    onCursor: p.onCursor,
    outSpan: 91,
    fineBelow: p.fineBelow,
  });
  const w = ctl.w;
  const span = w.b - w.a;
  const size = bucketDays(span, plotW, MIN_BUCKET_PX);
  const bs = useMemo(() => withTrail(buckets(values, w, size), values), [values, w, size]);
  const over = useMemo(
    () => (burned ? withTrail(buckets(burned, w, size), burned) : []),
    [burned, w, size],
  );
  const inView = (b: Bucket) => b.e > w.a && b.s < w.b;
  const vis = bs.filter(inView);
  const ovVis = over.filter(inView);
  const isFine = p.fineBelow !== undefined && span <= p.fineBelow;
  // A little past each edge, so the line runs off the plot instead of stopping short.
  const margin = span * 0.05;
  const finePts =
    isFine && p.fine ? between(p.fine.pts, w.a - margin, w.b + margin) : ([] as FinePt[]);
  const showFine = finePts.length > 0;
  const fineLine = showFine && !p.fine?.dots;
  const all = fineLine ? [] : [...vis.flatMap((b) => [b.min, b.max]), ...ovVis.map((b) => b.avg)];
  // A loop, not a spread: three days of minutes is past what Math.min(...) should be handed.
  let tlo = all.length ? Math.min(...all) : Number.POSITIVE_INFINITY;
  let thi = all.length ? Math.max(...all) : Number.NEGATIVE_INFINITY;
  for (const q of finePts) {
    if (q.v < tlo) tlo = q.v;
    if (q.v > thi) thi = q.v;
  }
  if (!Number.isFinite(tlo)) {
    tlo = 0;
    thi = 1;
  }
  const pad = (thi - tlo || Math.abs(thi) * 0.05 || 1) * 0.12;
  const [lo, hi] = useEasedRange(tlo - pad, thi + pad);

  const X = (d: number) => L + ((d - w.a) / span) * plotW;
  const Y = (v: number) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  const cx = (b: Bucket) => X((b.s + b.e) / 2);
  const pts = (list: Bucket[], k: "min" | "max" | "q1" | "q3" | "avg"): Pt[] =>
    list.map((b) => [cx(b), Y(b[k])]);
  const avg = pts(bs, "avg");
  const ovAvg = pts(over, "avg");
  const last = bs.at(-1);
  const pulse = p.live !== false && last && last.e >= values.length && w.b >= values.length - 0.5;
  const at = p.cursor !== null && p.cursor >= w.a && p.cursor < w.b ? p.cursor : null;
  const atDay = at === null ? null : Math.floor(at);
  const held = atDay === null ? undefined : bs.find((b) => atDay >= b.s && atDay < b.e);
  const heldBurned = atDay === null ? undefined : over.find((b) => atDay >= b.s && atDay < b.e);
  // Fine, the reading nearest the finger: a few minutes off on a line, half a day off on dots.
  const reach = p.fine?.dots ? 0.5 : Math.max(span / 100, 3 / 1440);
  const heldFine =
    at === null || !showFine
      ? undefined
      : finePts.reduce<FinePt | undefined>(
          (m, q) =>
            Math.abs(q.x - at) <= reach && (!m || Math.abs(q.x - at) < Math.abs(m.x - at)) ? q : m,
          undefined,
        );
  const segments: FinePt[][] = [];
  for (const q of finePts) {
    const seg = segments.at(-1);
    const prev = seg?.at(-1);
    if (seg && prev && (q.x - prev.x) * 1440 <= FINE_GAP_MIN * 1.5) seg.push(q);
    else segments.push([q]);
  }
  const finePath = (seg: FinePt[]) => smoothPath(seg.map((q): Pt => [X(q.x), Y(q.v)]));

  const yticks = niceTicks(lo, hi, 3).filter((v) => {
    const y = Y(v);
    return y >= T - 4 && y <= H - B + 2;
  });
  const xticks = isFine
    ? []
    : dayTicks(w, plotW, p.dateOf, 40).filter((t) => {
        const x = X(t.i + 0.5);
        return x > L + 12 && x < width - R - 12;
      });
  // Fine, the axis reads the wall clock: a tick every few hours, the date at midnight.
  const hourTicks: Array<{ x: number; text: string }> = [];
  if (isFine) {
    const every = HOUR_STEPS.find((h) => (h / 24 / span) * plotW >= 44) ?? 24;
    for (let i = Math.max(0, Math.floor(w.a)); i < Math.min(values.length, Math.ceil(w.b)); i++) {
      const d = p.dateOf(i);
      for (let h = 0; h < 24; h += every) {
        const t = new Date(d.getFullYear(), d.getMonth(), d.getDate(), h).getTime();
        const x = fineX(i, t, p.dateOf);
        const px = X(x);
        // A spring-forward day's skipped hour lands on the hour after it: one tick there, not two.
        if (px <= L + 14 || px >= width - R - 14 || x <= (hourTicks.at(-1)?.x ?? -1)) continue;
        const text = h === 0 ? `${MONTHS[d.getMonth()]} ${d.getDate()}` : shortClock(`${h}:00`);
        hourTicks.push({ x, text });
      }
    }
  }

  let readout: string | null = null;
  if (heldFine) {
    const t = timeAt(heldFine.x, p.dateOf);
    readout = `${MONTHS[t.getMonth()]} ${t.getDate()}, ${clockTime(t.toISOString())} · ${p.fmt(heldFine.v)}`;
  } else if (held) {
    const when = bucketLabel(held, p.dateOf);
    const one = held.e - held.s === 1;
    const own = one ? values[held.s] : null;
    // Under a week the band and `trail` are the trailing week's (withTrail), so the readout says so.
    const week =
      held.e - held.s < TRAIL_DAYS && held.trail !== undefined
        ? ` · week to here avg ${p.fmt(held.trail)}`
        : "";
    readout = one
      ? `${when} · ${own == null ? "none" : p.fmt(own)}${week}`
      : held.e - held.s < TRAIL_DAYS
        ? `${when} · avg ${p.fmt(held.avg)}${week}`
        : `${when} · ${p.fmt(held.min)} – ${p.fmt(held.max)} · avg ${p.fmt(held.avg)}`;
    if (heldBurned) readout += ` · burned ${p.fmt(heldBurned.avg)}`;
  }
  // A row with readings follows the finger; one without marks the day it falls in, where its
  // held dot is.
  const cursorX = at === null ? 0 : showFine ? X(heldFine?.x ?? at) : X((atDay ?? 0) + 0.5);
  const pillX = cursorX;

  return (
    <div className={`fb fb-${p.tone}`} ref={box}>
      {readout && (
        <output
          className="fb-readout"
          style={{ left: Math.max(4, Math.min(width - 4, pillX)) }}
          data-edge={pillX < width * 0.25 ? "start" : pillX > width * 0.75 ? "end" : undefined}
        >
          {readout}
        </output>
      )}
      <div
        ref={touch}
        className="fb-touch"
        role="application"
        aria-label={`${p.label}, arrow keys read a day`}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: keyboard-operable like InteractiveChart (←/→ step the day, Esc lets go)
        tabIndex={0}
      >
        <svg
          className="fb-svg"
          width={width}
          height={H}
          viewBox={`0 0 ${width} ${H}`}
          role="img"
          aria-label={p.label}
        >
          <defs>
            <clipPath id={`${uid}c`}>
              <rect x={L} y={0} width={plotW} height={H} />
            </clipPath>
            <linearGradient id={`${uid}g`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" className="fb-stop-hi" />
              <stop offset="1" className="fb-stop-lo" />
            </linearGradient>
            <filter id={`${uid}f`} x="-10%" y="-40%" width="120%" height="180%">
              <feGaussianBlur stdDeviation="4" />
            </filter>
            {burned && (
              <>
                {/* Above eaten and above burned: the gap is shaded by which line is on top. */}
                <clipPath id={`${uid}e`}>
                  <path d={`${smoothPath(avg)}L${width},${Y(lo) - 999}L0,${Y(lo) - 999}Z`} />
                </clipPath>
                <clipPath id={`${uid}b`}>
                  <path d={`${smoothPath(ovAvg)}L${width},${Y(lo) - 999}L0,${Y(lo) - 999}Z`} />
                </clipPath>
              </>
            )}
          </defs>
          {yticks.map((v) => (
            <g key={v}>
              <line className="fb-grid" x1={L} x2={width - R} y1={Y(v)} y2={Y(v)} />
              <text
                className="fb-axis"
                x={L - 6}
                y={Y(v)}
                textAnchor="end"
                dominantBaseline="middle"
              >
                {(p.yfmt ?? compact)(v)}
              </text>
            </g>
          ))}
          {xticks.map((t) => {
            const d = p.dateOf(t.i);
            const text = t.month
              ? `${MONTHS[d.getMonth()]}${d.getMonth() === 0 ? ` '${String(d.getFullYear()).slice(2)}` : ""}`
              : `${MONTHS[d.getMonth()]} ${d.getDate()}`;
            return (
              <text key={t.i} className="fb-axis" x={X(t.i + 0.5)} y={H - 6} textAnchor="middle">
                {text}
              </text>
            );
          })}
          {hourTicks.map((t) => (
            <text key={t.x} className="fb-axis" x={X(t.x)} y={H - 6} textAnchor="middle">
              {t.text}
            </text>
          ))}
          <g clipPath={`url(#${uid}c)`}>
            {fineLine &&
              segments.map((seg) => {
                if (seg.length < 2) return null;
                const d = finePath(seg);
                return (
                  <g key={seg[0]?.x}>
                    <path
                      className="fb-fine-area"
                      d={`${d}L${X(seg.at(-1)?.x ?? 0)},${H - B}L${X(seg[0]?.x ?? 0)},${H - B}Z`}
                    />
                    <path className="fb-avg fb-fine" data-testid="fb-fine" d={d} />
                  </g>
                );
              })}
            {!fineLine && (
              <>
                {burned && ovAvg.length > 1 && avg.length > 1 && (
                  <>
                    <path
                      className="fb-deficit"
                      clipPath={`url(#${uid}e)`}
                      d={`${smoothPath(ovAvg)}L${width},${H}L0,${H}Z`}
                    />
                    <path
                      className="fb-surplus"
                      clipPath={`url(#${uid}b)`}
                      d={`${smoothPath(avg)}L${width},${H}L0,${H}Z`}
                    />
                  </>
                )}
                <path
                  className="fb-band"
                  fill={`url(#${uid}g)`}
                  d={bandPath(pts(bs, "max"), pts(bs, "min"))}
                />
                <path className="fb-mid" d={bandPath(pts(bs, "q3"), pts(bs, "q1"))} />
                {size === 1 &&
                  !showFine &&
                  bs.map((b) => {
                    const v = values[b.s];
                    return v == null ? null : (
                      <circle key={b.s} className="fb-dot" cx={cx(b)} cy={Y(v)} r={2} />
                    );
                  })}
                {showFine ? (
                  <>
                    <path className="fb-avg fb-fine" data-testid="fb-fine" d={finePath(finePts)} />
                    {finePts.map((q, k) => (
                      <circle
                        // biome-ignore lint/suspicious/noArrayIndexKey: two weigh-ins can share a moment.
                        key={k}
                        className="fb-dot fb-fine-dot"
                        cx={X(q.x)}
                        cy={Y(q.v)}
                        r={3}
                      />
                    ))}
                  </>
                ) : (
                  <>
                    <path className="fb-glow" d={smoothPath(avg)} filter={`url(#${uid}f)`} />
                    <path className="fb-avg" d={smoothPath(avg)} data-testid="fb-avg" />
                  </>
                )}
                {burned && (
                  <path className="fb-burned" d={smoothPath(ovAvg)} data-testid="fb-burned" />
                )}
                {pulse && !isFine && last && (
                  <g className="fb-pulse" transform={`translate(${cx(last)},${Y(last.avg)})`}>
                    <circle className="fb-pulse-ring" r={4} />
                    <circle className="fb-pulse-dot" r={3.5} />
                  </g>
                )}
              </>
            )}
          </g>
          {at !== null && (
            <line
              className="fb-cursor"
              data-testid="fb-cursor"
              x1={cursorX}
              x2={cursorX}
              y1={T - 6}
              y2={H - B}
            />
          )}
          {heldFine ? (
            <circle className="fb-held" cx={X(heldFine.x)} cy={Y(heldFine.v)} r={4} />
          ) : (
            held && !fineLine && <circle className="fb-held" cx={cx(held)} cy={Y(held.avg)} r={4} />
          )}
        </svg>
      </div>
    </div>
  );
}
