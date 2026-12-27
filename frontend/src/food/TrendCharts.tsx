// The two Trends charts, drawn as small SVGs (mock docs/mocks/food-tracker/trends.html). Not
// InteractiveChart: that is a 300px zoom-and-pan line for one series, and these need dots under
// an average line and bars under a weekly step, at card height, with nothing to pan. No goal
// line: the owner set no target. Calories burned (F3, Health Connect) ride the calorie bars as a
// line, so eaten and burned read on one scale.
//
// F4 (health-tabs/dir-a-cards.html with direction C's cursor): both charts share one time axis,
// a day per equal slot, so a tap or drag on either sets one day across them, drawn as a line on
// each and read out above them by TrendsView. F5 adds sleep as a third row on the same axis.

import { localDate } from "./format";
import { DAILY_BARS_MAX, shortDate, weeks } from "./trends";
import type { AveragePoint, TrendDay, WeightEntry } from "./types";

const W = 360;
const L = 30;
const R = 6;

/** The centre of day `i`'s slot of `n`: one axis for every chart, so a cursor lines up. */
function xAt(i: number, n: number): number {
  return L + ((i + 0.5) * (W - L - R)) / Math.max(1, n);
}

/** The day slot under a pointer on a chart drawn `W` wide. */
export function dayAt(clientX: number, box: { left: number; width: number }, n: number): number {
  const x = ((clientX - box.left) / Math.max(1, box.width)) * W;
  const i = Math.floor(((x - L) * n) / (W - L - R));
  return Math.min(n - 1, Math.max(0, i));
}

export interface CursorProps {
  /** The day under the cursor, an index into the span's days. */
  cursor?: number | null | undefined;
  onCursor?: ((i: number) => void) | undefined;
}

function pointer(n: number, onCursor: CursorProps["onCursor"]) {
  if (!onCursor) return {};
  const at = (e: { clientX: number; currentTarget: Element }) =>
    onCursor(dayAt(e.clientX, e.currentTarget.getBoundingClientRect(), n));
  return {
    onPointerDown: at,
    onPointerMove: (e: {
      clientX: number;
      currentTarget: Element;
      buttons: number;
      pointerType: string;
    }) => {
      if (e.buttons > 0 || e.pointerType === "touch") at(e);
    },
  };
}

function CursorLine({ i, n, h }: { i: number | null | undefined; n: number; h: number }) {
  if (i === null || i === undefined || i < 0 || i >= n) return null;
  const x = xAt(i, n);
  return <line className="ft-cursor" data-testid="ft-cursor" x1={x} x2={x} y1={4} y2={h - 18} />;
}

/** Four date labels spread across the span, the last one the span's end. */
function dateLabels(dates: string[]): Array<[number, string]> {
  const n = dates.length;
  if (n === 0) return [];
  const at = [0, Math.round((n - 1) / 3), Math.round(((n - 1) * 2) / 3), n - 1];
  return [...new Set(at)].map((i) => [i, shortDate(dates[i] as string)]);
}

export function WeightChart({
  dates,
  weights,
  avg,
  cursor,
  onCursor,
}: {
  dates: string[];
  weights: WeightEntry[];
  avg: AveragePoint[];
} & CursorProps) {
  const H = 170;
  const index = new Map(dates.map((d, i) => [d, i]));
  const n = dates.length;
  const dots = weights
    .map((w) => ({ i: index.get(localDate(new Date(w.measured_at))), v: w.value, id: w.id }))
    .filter((d): d is { i: number; v: number; id: string } => d.i !== undefined);
  const line = avg
    .map((p) => ({ i: index.get(p.date), v: p.value }))
    .filter((p): p is { i: number; v: number } => p.i !== undefined);
  const all = [...dots.map((d) => d.v), ...line.map((p) => p.v)];
  const lo = Math.floor(Math.min(...all) - 1);
  const hi = Math.ceil(Math.max(...all) + 1);
  const y = (v: number) => 10 + (1 - (v - lo) / (hi - lo)) * (H - 34);
  const path = line
    .map((p, k) => `${k ? "L" : "M"}${xAt(p.i, n).toFixed(1)},${y(p.v).toFixed(1)}`)
    .join("");
  const end = line.at(-1);
  const labels = dateLabels(dates);
  return (
    <svg
      className="ft-chart"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label="Weight over the span"
      {...pointer(n, onCursor)}
    >
      <CursorLine i={cursor} n={n} h={H} />
      {[lo, Math.round((lo + hi) / 2), hi].map((v) => (
        <g key={v}>
          <line className="ft-grid" x1={L} x2={W - R} y1={y(v)} y2={y(v)} />
          <text className="ft-axis" x={0} y={y(v) + 4}>
            {v}
          </text>
        </g>
      ))}
      {dots.map((d) => (
        <circle
          key={d.id}
          className="ft-dot"
          cx={xAt(d.i, n)}
          cy={y(d.v)}
          r={n > 120 ? 1.6 : 2.6}
        />
      ))}
      {path && <path className="ft-avg" d={path} />}
      {end && <circle className="ft-avg-end" cx={xAt(end.i, n)} cy={y(end.v)} r={5} />}
      {labels.map(([i, t], k) => (
        <text
          key={i}
          className="ft-axis"
          x={xAt(i, n)}
          y={H - 4}
          textAnchor={k === 0 ? "start" : k === labels.length - 1 ? "end" : "middle"}
        >
          {t}
        </text>
      ))}
    </svg>
  );
}

/** Calories burned as one line over the bars, broken where a day has none. Today's running
 *  total is left off: it would dip the line every morning. */
function burnedPath(
  points: Array<number | null>,
  x: (i: number) => number,
  y: (k: number) => number,
) {
  let path = "";
  let joined = false;
  points.forEach((v, i) => {
    if (v === null) {
      joined = false;
      return;
    }
    path += `${joined ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    joined = true;
  });
  return path;
}

export function CaloriesChart({
  days,
  today,
  cursor,
  onCursor,
}: { days: TrendDay[]; today: string } & CursorProps) {
  const H = 150;
  const daily = days.length <= DAILY_BARS_MAX;
  const wk = weeks(days, today);
  const values = daily ? days.map((d) => d.kcal) : wk.map((w) => w.avg);
  const burned = daily
    ? days.map((d) => (d.date === today ? null : d.burned_kcal))
    : wk.map((w) => w.burned);
  const top = Math.max(3400, ...[...values, ...burned].map((v) => (v ?? 0) * 1.08));
  const y = (k: number) => 8 + (1 - k / top) * (H - 30);
  const n = values.length;
  const bw = (W - L - R) / n;
  const gap = Math.min(3, bw * 0.25);
  const ticks = [1000, 2000, 3000, 4000, 5000].filter((k) => k < top);
  const burnedLine = burnedPath(burned, (i) => L + (i + 0.5) * bw, y);
  return (
    <svg
      className="ft-chart"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label={daily ? "Calories each day" : "Calories, weekly average"}
      {...pointer(days.length, onCursor)}
    >
      <CursorLine i={cursor} n={days.length} h={H} />
      {ticks.map((k) => (
        <g key={k}>
          <line className="ft-grid" x1={L} x2={W - R} y1={y(k)} y2={y(k)} />
          <text className="ft-axis" x={0} y={y(k) + 4}>
            {k / 1000}k
          </text>
        </g>
      ))}
      {values.map((v, i) =>
        v === null ? null : (
          <rect
            // biome-ignore lint/suspicious/noArrayIndexKey: one bar per position in a fixed span.
            key={i}
            className={`ft-bar${daily && days[i]?.date === today ? " ft-bar-today" : ""}`}
            data-testid="ft-bar"
            x={L + i * bw + gap / 2}
            y={y(v)}
            width={Math.max(1, bw - gap)}
            height={y(0) - y(v)}
            rx={Math.min(2.5, bw / 4)}
          />
        ),
      )}
      {daily &&
        wk.map((w) =>
          w.avg === null ? null : (
            <line
              key={w.start}
              className="ft-step"
              x1={L + w.start * bw}
              x2={L + (w.start + w.length) * bw}
              y1={y(w.avg)}
              y2={y(w.avg)}
            />
          ),
        )}
      {burnedLine && <path className="ft-burned" d={burnedLine} data-testid="ft-burned" />}
      {burned.map((v, i) =>
        v === null || burned[i - 1] != null || burned[i + 1] != null ? null : (
          // A day with no neighbour draws no line, so it is a dot.
          <circle
            // biome-ignore lint/suspicious/noArrayIndexKey: one point per position in a fixed span.
            key={i}
            className="ft-burned-dot"
            cx={L + (i + 0.5) * bw}
            cy={y(v)}
            r={2.5}
          />
        ),
      )}
      <text className="ft-axis" x={L} y={H - 4}>
        {days[0] ? shortDate(days[0].date) : ""}
      </text>
      <text className="ft-axis" x={W - R} y={H - 4} textAnchor="end">
        Today
      </text>
    </svg>
  );
}

/** Hours asleep (F5, Health Connect) as bars on the same axis as the other rows: one a night, or
 *  each week's average past DAILY_BARS_MAX, with a faint 8 h line to read them against. A night
 *  is filed under the day it ended, so today's bar is last night and is drawn whole. */
export function SleepChart({
  days,
  today,
  cursor,
  onCursor,
}: { days: TrendDay[]; today: string } & CursorProps) {
  const H = 120;
  const daily = days.length <= DAILY_BARS_MAX;
  const values = daily
    ? days.map((d) => (d.asleep_min == null ? null : d.asleep_min / 60))
    : weeks(days, today).map((w) => (w.slept === null ? null : w.slept / 60));
  const top = Math.max(10, ...values.map((v) => (v ?? 0) * 1.08));
  const y = (h: number) => 8 + (1 - h / top) * (H - 30);
  const n = values.length;
  const bw = (W - L - R) / n;
  const gap = Math.min(3, bw * 0.25);
  return (
    <svg
      className="ft-chart"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label={daily ? "Hours asleep each night" : "Hours asleep, weekly average"}
      {...pointer(days.length, onCursor)}
    >
      <CursorLine i={cursor} n={days.length} h={H} />
      {[4, 8].map((h) => (
        <g key={h}>
          <line
            className={h === 8 ? "ft-grid ft-sleep-ref" : "ft-grid"}
            x1={L}
            x2={W - R}
            y1={y(h)}
            y2={y(h)}
          />
          <text className="ft-axis" x={0} y={y(h) + 4}>
            {h}h
          </text>
        </g>
      ))}
      {values.map((v, i) =>
        v === null ? null : (
          <rect
            // biome-ignore lint/suspicious/noArrayIndexKey: one bar per position in a fixed span.
            key={i}
            className="ft-sleep-bar"
            data-testid="ft-sleep-bar"
            x={L + i * bw + gap / 2}
            y={y(v)}
            width={Math.max(1, bw - gap)}
            height={y(0) - y(v)}
            rx={Math.min(2.5, bw / 4)}
          />
        ),
      )}
      <text className="ft-axis" x={L} y={H - 4}>
        {days[0] ? shortDate(days[0].date) : ""}
      </text>
      <text className="ft-axis" x={W - R} y={H - 4} textAnchor="end">
        Today
      </text>
    </svg>
  );
}
