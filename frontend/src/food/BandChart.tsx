// One Trends row as option A draws it (mocks/food-tracker/trends-graphs, owner's pick 2026-12-27):
// a glowing average line inside a soft low-to-high band, the middle half shaded deeper. The window
// decides the bucket: a day each when zoomed in (then the band is the trailing week's spread and
// the real readings show as dots), up to a month each at a year. Calories add burned as a dashed
// line, the gap shaded green where more was burned and rose where more was eaten. Drawn as an SVG
// at the element's own width so text never scales.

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
  const all = [...vis.flatMap((b) => [b.min, b.max]), ...ovVis.map((b) => b.avg)];
  const tlo = all.length ? Math.min(...all) : 0;
  const thi = all.length ? Math.max(...all) : 1;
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
  const held = at === null ? undefined : bs.find((b) => at >= b.s && at < b.e);
  const heldBurned = at === null ? undefined : over.find((b) => at >= b.s && at < b.e);

  const yticks = niceTicks(lo, hi, 3).filter((v) => {
    const y = Y(v);
    return y >= T - 4 && y <= H - B + 2;
  });
  const xticks = dayTicks(w, plotW, p.dateOf, 40).filter((t) => {
    const x = X(t.i + 0.5);
    return x > L + 12 && x < width - R - 12;
  });

  let readout: string | null = null;
  if (held) {
    const when = bucketLabel(held, p.dateOf);
    const one = held.e - held.s === 1;
    const own = one ? values[held.s] : null;
    // Under a week the band is the trailing week's (withTrail), so the readout says so.
    const trail = held.e - held.s < TRAIL_DAYS ? "week to here " : "";
    readout = one
      ? `${when} · ${own == null ? "none" : p.fmt(own)} · ${trail}avg ${p.fmt(held.avg)}`
      : `${when} · ${trail}${p.fmt(held.min)} – ${p.fmt(held.max)} · avg ${p.fmt(held.avg)}`;
    if (heldBurned) readout += ` · burned ${p.fmt(heldBurned.avg)}`;
  }
  const pillX = at === null ? 0 : X(at + 0.5);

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
          <g clipPath={`url(#${uid}c)`}>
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
              bs.map((b) => {
                const v = values[b.s];
                return v == null ? null : (
                  <circle key={b.s} className="fb-dot" cx={cx(b)} cy={Y(v)} r={2} />
                );
              })}
            <path className="fb-glow" d={smoothPath(avg)} filter={`url(#${uid}f)`} />
            <path className="fb-avg" d={smoothPath(avg)} data-testid="fb-avg" />
            {burned && <path className="fb-burned" d={smoothPath(ovAvg)} data-testid="fb-burned" />}
            {pulse && last && (
              <g className="fb-pulse" transform={`translate(${cx(last)},${Y(last.avg)})`}>
                <circle className="fb-pulse-ring" r={4} />
                <circle className="fb-pulse-dot" r={3.5} />
              </g>
            )}
          </g>
          {at !== null && (
            <line
              className="fb-cursor"
              data-testid="fb-cursor"
              x1={X(at + 0.5)}
              x2={X(at + 0.5)}
              y1={T - 6}
              y2={H - B}
            />
          )}
          {held && <circle className="fb-held" cx={cx(held)} cy={Y(held.avg)} r={4} />}
        </svg>
      </div>
    </div>
  );
}
