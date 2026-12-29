// A watched device's lane: its stretches online over [from, to], and the axis under or over
// it (binding mock docs/mocks/lan-devices/c-timeline-lanes.html). Green answered, a quiet rose
// checked and absent, the surface before it was watched and after now, amber a check it just
// missed, gray while the box couldn't look. Shared by the Home network lanes, a device's week
// and the task trigger's dry run.

import { type Stretch, clip, localMidnight, midnights, tickLabel, ticks, weekday } from "./lanTime";

const W = 1000;

export function Strip({
  st,
  created,
  from,
  to,
  now,
  height = 10,
  days = false,
  missedFrom = null,
  unknownFrom = null,
}: {
  st: Stretch[];
  created: number;
  from: number;
  to: number;
  now: number;
  height?: number;
  /** A hairline at each local midnight. */
  days?: boolean;
  missedFrom?: number | null;
  unknownFrom?: number | null;
}) {
  const x = (t: number) => ((t - from) / (to - from)) * W;
  const seen = Math.max(from, created);
  const lim = Math.min(to, now);
  const rects: { k: string; x: number; w: number; fill: string; o?: number }[] = [];
  if (seen > from)
    rects.push({
      k: "before",
      x: 0,
      w: x(Math.min(seen, to)),
      fill: "var(--surface-2)",
    });
  if (lim > seen)
    rects.push({
      k: "away",
      x: x(seen),
      w: x(lim) - x(seen),
      fill: "var(--rose)",
      o: 0.32,
    });
  for (const [a, b] of clip(st, seen, lim, now)) {
    rects.push({
      k: `on${a}`,
      x: x(a),
      w: Math.max(1.5, x(b) - x(a)),
      fill: "var(--green)",
    });
  }
  if (missedFrom !== null && missedFrom < lim) {
    const a = Math.max(from, missedFrom);
    rects.push({
      k: "missed",
      x: x(a),
      w: x(lim) - x(a),
      fill: "var(--amber)",
    });
  }
  if (unknownFrom !== null && unknownFrom < lim) {
    const a = Math.max(from, unknownFrom);
    rects.push({
      k: "unknown",
      x: x(a),
      w: x(lim) - x(a),
      fill: "var(--text-3)",
    });
  }
  if (lim < to)
    rects.push({
      k: "after",
      x: x(lim),
      w: W - x(lim),
      fill: "var(--surface-2)",
      o: 0.6,
    });
  if (days) {
    for (const m of midnights(from, to)) {
      rects.push({ k: `d${m}`, x: x(m) - 1.5, w: 3, fill: "var(--surface)" });
    }
  }
  return (
    <svg
      className="lan-strip"
      viewBox={`0 0 ${W} ${height}`}
      preserveAspectRatio="none"
      style={{ height }}
      aria-hidden="true"
    >
      {rects.map((r) => (
        <rect
          key={r.k}
          x={r.x}
          y={0}
          width={Math.max(0, r.w)}
          height={height}
          style={{ fill: r.fill, opacity: r.o }}
        />
      ))}
    </svg>
  );
}

const at = (t: number, from: number, to: number) => ((t - from) / (to - from)) * 100;

/** Clock labels every `stepMin` (six hours unless zoomed), and "now" at the right edge when
 *  the axis ends now. */
export function AxisTicks({
  from,
  to,
  now,
  showNow = true,
  stepMin = 360,
}: {
  from: number;
  to: number;
  now: number;
  showNow?: boolean;
  stepMin?: number;
}) {
  const nowShown = showNow && to >= now;
  const marks = ticks(from, to, stepMin).filter((t) => {
    const x = at(t, from, to);
    return x >= 5 && x <= 95 && !(nowShown && x > 84);
  });
  return (
    <div className="lan-axis" aria-hidden="true">
      {marks.map((t) => (
        <span key={t} style={{ left: `${at(t, from, to)}%` }}>
          {tickLabel(t)}
        </span>
      ))}
      {nowShown && (
        <span className="lan-axis-end" style={{ left: "100%" }}>
          now
        </span>
      )}
    </div>
  );
}

/** A day's name under the middle of each local day the axis covers. */
export function AxisDays({
  from,
  to,
  now,
}: {
  from: number;
  to: number;
  now: number;
}) {
  const starts = [localMidnight(from), ...midnights(from, to)];
  return (
    <div className="lan-axis" aria-hidden="true">
      {starts.map((d, i) => {
        const a = Math.max(from, d);
        const b = Math.min(to, starts[i + 1] ?? to);
        const x = at((a + b) / 2, from, to);
        // A day cut short at either edge keeps its name inside the axis.
        const edge = x > 92 ? "lan-axis-end" : x < 8 ? "lan-axis-start" : undefined;
        return (
          <span
            key={d}
            className={edge}
            style={{ left: `${edge === "lan-axis-end" ? 100 : edge ? 0 : x}%` }}
          >
            {d === localMidnight(now) ? "Today" : weekday(d + 12 * 3_600_000)}
          </span>
        );
      })}
    </div>
  );
}

/** The vertical hairlines across a lane's bar, and the now line at its right edge. Laid over
 *  the bar alone, never its name and share above it (owner, 2026-12-29). */
export function LaneGrid({
  from,
  to,
  now,
  marks,
}: {
  from: number;
  to: number;
  now: number;
  marks: number[];
}) {
  return (
    <div className="lan-grid" aria-hidden="true">
      {marks.map((t) => (
        <i key={t} style={{ left: `${at(t, from, to)}%` }} />
      ))}
      {to >= now && <i className="now" style={{ left: "calc(100% - 2px)" }} />}
    </div>
  );
}
