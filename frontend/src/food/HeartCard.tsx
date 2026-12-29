// Today's heart rate as its own card (owner, 2026-12-28: the pill inside Last night "looks tacked
// on"): the day's resting rate against the 7 days before, its lowest and highest, and the day's
// minute line as a small chart. The whole card opens the full day (HeartDaySheet), as Last night
// opens its night. Hidden on a day with neither a resting rate nor a line.

import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { dayBounds, dayPoints } from "./HeartDaySheet";
import { type Pt, runPaths, runs } from "./bands";
import { useWidth } from "./chartWindow";
import { tzOffsetMinutes } from "./format";
import type { HeartLine } from "./types";

const H = 46;

export function HeartCard({
  date,
  restingBpm,
  restingAvg7 = null,
  refresh = 0,
  onOpen,
}: {
  date: string;
  restingBpm: number | null;
  restingAvg7?: number | null;
  /** Bumped when the day is read again (a sync, a reload): the line is read again with it. */
  refresh?: number;
  onOpen: () => void;
}) {
  const [line, setLine] = useState<HeartLine | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `refresh` asks for the same day again.
  useEffect(() => {
    let gone = false;
    const { t0, t1 } = dayBounds(date);
    api
      .foodHeartDay(date, tzOffsetMinutes(t0), tzOffsetMinutes(t1))
      .then((d) => !gone && setLine(d))
      // The line is a garnish here: a failed read keeps the line it had, or the resting rate.
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [date, refresh]);
  const shown = line?.date === date ? line : null;
  const resting = shown?.resting_bpm ?? restingBpm;
  const pts = useMemo(() => (shown ? dayPoints(date, shown) : []), [date, shown]);
  if (resting === null && pts.length < 2) return null;
  const low = shown?.min_bpm ?? null;
  const high = shown?.max_bpm ?? null;
  return (
    <section className="food-card food-pad fh-card" aria-label="Heart rate">
      <button type="button" className="food-sleep-open" onClick={onOpen}>
        <span>
          See the day <span aria-hidden="true">›</span>
        </span>
      </button>
      <span className="food-lab">Heart rate</span>
      <span className="fh-top">
        {resting !== null ? (
          <span className="food-mid">
            {resting}
            <small>bpm resting</small>
          </span>
        ) : (
          <span className="food-weight-none">No resting rate yet</span>
        )}
        {resting !== null && restingAvg7 !== null && (
          <span className="food-sleep-cmp">7-day {Math.round(restingAvg7)}</span>
        )}
      </span>
      {pts.length > 1 && <Spark date={date} pts={pts} />}
      {(low !== null || high !== null) && (
        <span className="fh-range">
          Lowest <b>{low ?? "–"}</b> · highest <b>{high ?? "–"}</b>
        </span>
      )}
    </section>
  );
}

function Spark({ date, pts }: { date: string; pts: { m: number; v: number }[] }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const { minutes } = dayBounds(date);
  const vs = pts.map((p) => p.v);
  const lo = Math.min(...vs) - 2;
  const hi = Math.max(...vs) + 2;
  const X = (m: number) => (m / minutes) * width;
  const Y = (v: number) => 2 + (1 - (v - lo) / (hi - lo)) * (H - 4);
  // Broken where the watch was off: a curve across the gap looped back on itself at both ends.
  const { line, area } = runPaths(
    runs(pts).map((run) => run.map((p): Pt => [X(p.m), Y(p.v)])),
    H,
  );
  return (
    <div className="fh-spark" ref={box}>
      <svg
        width={width}
        height={H}
        viewBox={`0 0 ${width} ${H}`}
        role="img"
        aria-label={`Heart rate through the day, ${Math.min(...vs)} to ${Math.max(...vs)} bpm`}
      >
        <path className="sn-heart-area" d={area} />
        <path className="sn-heart-line fh-line" data-testid="fh-line" d={line} />
      </svg>
    </div>
  );
}
