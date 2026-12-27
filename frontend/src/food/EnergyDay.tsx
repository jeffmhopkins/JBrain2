// The day since midnight, opened from Today's energy card (owner's pick 2026-12-27, "A goes into
// B"; mock docs/mocks/food-tracker/energy-today/index.html, "B · Through the day"). Eaten climbs
// a step at each meal, burned climbs to its running total, and the space between them is tinted
// by whichever is ahead. On a live day a dashed line carries burned on to where the owner's days
// usually end, marked on the midnight edge. Health Connect sends one running total, not when it
// was burned, so burned is a straight climb and the sheet says so.

import { useId } from "react";
import { Sheet } from "../components/Sheet";
import { energyHeadline } from "./EnergyCard";
import { useWidth } from "./chartWindow";
import { kcalText, shortClock } from "./format";
import type { Typical } from "./types";

const DAY = 1440;
const H = 168;
const TOP = 22;
const AXIS = 20;

export interface MealPoint {
  id: string;
  /** Minutes after local midnight. */
  minute: number;
  kcal: number;
}

const minuteOf = (hhmm: string) => {
  const [h = 0, m = 0] = hhmm.split(":").map(Number);
  return h * 60 + m;
};

const hhmm = (minute: number) => {
  const m = Math.round(minute);
  return `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
};

/** Where the owner's days usually end: a live day's usual is scaled to the hour, so unscale it. */
export function usualDayEnd(t: Typical | null, at: string | null): Typical | null {
  if (!t) return null;
  const cut = at ? minuteOf(at) : DAY;
  if (!t.scaled || cut <= 0 || cut >= DAY) return t;
  const k = DAY / cut;
  return { ...t, avg: t.avg * k, lo: t.lo * k, hi: t.hi * k };
}

/** The eaten line: flat between meals, a step up at each. */
export function eatenSteps(
  meals: MealPoint[],
  end: number,
  x: (m: number) => number,
  y: (v: number) => number,
): string {
  let d = `M0,${y(0).toFixed(1)}`;
  let total = 0;
  for (const m of [...meals].sort((a, b) => a.minute - b.minute)) {
    if (m.minute > end) break;
    total += m.kcal;
    d += ` H${x(m.minute).toFixed(1)} V${y(total).toFixed(1)}`;
  }
  return `${d} H${x(end).toFixed(1)}`;
}

export function EnergyDay({
  title,
  meals,
  burned,
  protein,
  typicalEaten,
  typicalBurned,
  typicalAt,
  nowMinute,
  onClose,
}: {
  title: string;
  meals: MealPoint[];
  burned: number | null;
  protein: number;
  typicalEaten: Typical | null;
  typicalBurned: Typical | null;
  typicalAt: string | null;
  /** Minutes after local midnight on a live day; null for a day that's over. */
  nowMinute: number | null;
  onClose: () => void;
}) {
  const [box, W] = useWidth<HTMLDivElement>();
  const glow = `ed${useId().replace(/:/g, "")}`;
  const live = nowMinute !== null;
  // The burn and the usuals were read at `typicalAt`: end the day there, not at the device's
  // clock, or a sheet opened hours after the read would stretch an old total out to now.
  const end = live ? Math.max(1, Math.min(DAY, typicalAt ? minuteOf(typicalAt) : nowMinute)) : DAY;
  // Only what's on the line counts, so a meal timed after the read can't skew the headline.
  const shown = meals.filter((m) => m.minute <= end);
  const eaten = shown.reduce((t, m) => t + m.kcal, 0);
  const head = energyHeadline(eaten, burned, live);
  const dayEnd = usualDayEnd(typicalBurned, live ? typicalAt : null);
  const max =
    Math.max(
      burned ?? 0,
      eaten,
      dayEnd?.hi ?? 0,
      typicalBurned?.hi ?? 0,
      typicalEaten?.hi ?? 0,
      1,
    ) * 1.06;
  const x = (m: number) => (m / DAY) * W;
  const y = (v: number) => TOP + H - (Math.min(v, max) / max) * H;
  const eatenAt = (m: number) => shown.reduce((t, p) => t + (p.minute <= m ? p.kcal : 0), 0);
  const burnedAt = (m: number) => (burned === null ? 0 : (m / end) * burned);

  // The gap between the lines, as two bands that are zero-height wherever the other side leads.
  const top: string[] = [];
  const underE: string[] = [];
  const underB: string[] = [];
  if (burned !== null) {
    for (let m = 0; m <= end; m = m + 4 > end && m < end ? end : m + 4) {
      const b = burnedAt(m);
      const e = eatenAt(m);
      const px = x(m).toFixed(1);
      top.push(`${px},${y(Math.max(b, e)).toFixed(1)}`);
      underE.push(`${px},${y(e).toFixed(1)}`);
      underB.push(`${px},${y(b).toFixed(1)}`);
    }
  }
  const band = (under: string[]) => [...top, ...[...under].reverse()].join(" ");
  const steps = eatenSteps(shown, end, x, y);
  const nowLeft = end > DAY * 0.8;
  let running = 0;

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="ed">
        <div className="fe-hero">
          <b className={head.tone ? `fe-net fe-net-${head.tone}` : "fe-net"}>{head.big}</b>
          <span>{head.rest}</span>
        </div>
        <div className="ed-pair">
          {burned !== null && (
            <span className="fe-burned">
              <span className="fe-pip" aria-hidden="true" />
              <b>{kcalText(burned)}</b> burned
            </span>
          )}
          <span className="fe-eaten">
            <span className="fe-pip" aria-hidden="true" />
            <b>{kcalText(eaten)}</b> eaten
          </span>
          {protein > 0 && (
            <span>
              <b>{Math.round(protein)} g</b> protein
            </span>
          )}
        </div>
        <div ref={box} className="ed-chart">
          <svg
            width={W}
            height={TOP + H + AXIS}
            viewBox={`0 0 ${W} ${TOP + H + AXIS}`}
            role="img"
            aria-label={`Since midnight: eaten ${kcalText(eaten)} kcal${burned === null ? "" : `, burned ${kcalText(burned)} kcal`}`}
          >
            <defs>
              <filter id={glow} x="-10%" y="-30%" width="120%" height="160%">
                <feGaussianBlur stdDeviation="3.5" />
              </filter>
            </defs>
            {[0, 360, 720, 1080, DAY].map((m, i) => (
              <g key={m}>
                <line className="ed-grid" x1={x(m)} x2={x(m)} y1={TOP} y2={TOP + H} />
                <text
                  className="ed-axis"
                  x={x(m)}
                  y={TOP + H + 15}
                  textAnchor={i === 0 ? "start" : i === 4 ? "end" : "middle"}
                >
                  {["12a", "6a", "noon", "6p", "12a"][i]}
                </text>
              </g>
            ))}
            <line className="ed-base" x1={0} x2={W} y1={TOP + H} y2={TOP + H} />
            {dayEnd && burned !== null && (
              <g className="ed-dayend">
                <rect
                  className="ed-range"
                  x={W - 5}
                  y={y(dayEnd.hi)}
                  width={5}
                  height={Math.max(2, y(dayEnd.lo) - y(dayEnd.hi))}
                  rx={2}
                />
                <line
                  className="ed-tick"
                  x1={W - 9}
                  x2={W + 3}
                  y1={y(dayEnd.avg)}
                  y2={y(dayEnd.avg)}
                />
                {live && (
                  <line
                    className="ed-ahead"
                    x1={x(end)}
                    y1={y(burned)}
                    x2={W - 9}
                    y2={y(dayEnd.avg)}
                  />
                )}
              </g>
            )}
            {burned !== null && (
              <>
                <polygon className="ed-lead-burned" points={band(underE)} />
                <polygon className="ed-lead-eaten" points={band(underB)} />
                <line
                  className="ed-glow ed-burned"
                  x1={0}
                  y1={y(0)}
                  x2={x(end)}
                  y2={y(burned)}
                  filter={`url(#${glow})`}
                />
                <line className="ed-line ed-burned" x1={0} y1={y(0)} x2={x(end)} y2={y(burned)} />
              </>
            )}
            <path className="ed-glow ed-eaten" d={steps} filter={`url(#${glow})`} />
            <path className="ed-line ed-eaten" d={steps} />
            {[...shown]
              .sort((a, b) => a.minute - b.minute)
              .map((m) => {
                running += m.kcal;
                return (
                  <circle key={m.id} className="ed-meal" cx={x(m.minute)} cy={y(running)} r={3.2} />
                );
              })}
            {live && (
              <g>
                <line className="ed-now" x1={x(end)} x2={x(end)} y1={TOP - 6} y2={TOP + H} />
                {typicalBurned && burned !== null && (
                  <line
                    className="ed-tick"
                    x1={x(end) - 6}
                    x2={x(end) + 6}
                    y1={y(typicalBurned.avg)}
                    y2={y(typicalBurned.avg)}
                  />
                )}
                {typicalEaten && typicalEaten.avg > 0 && (
                  <line
                    className="ed-tick ed-tick-eaten"
                    x1={x(end) - 6}
                    x2={x(end) + 6}
                    y1={y(typicalEaten.avg)}
                    y2={y(typicalEaten.avg)}
                  />
                )}
                <text
                  className="ed-axis"
                  x={x(end) + (nowLeft ? -6 : 6)}
                  y={TOP - 8}
                  textAnchor={nowLeft ? "end" : "start"}
                >
                  now {shortClock(hhmm(end))}
                </text>
              </g>
            )}
          </svg>
        </div>
        <p className="ed-key">
          {dayEnd && burned !== null
            ? `Right edge: where your ${dayEnd.days}-day usual ends${live ? ", with burned's usual rest of the day dashed" : ""}. `
            : ""}
          {live && (typicalBurned || typicalEaten)
            ? "Ticks on the now line: your usual by now. "
            : ""}
          {live && typicalBurned?.scaled
            ? "Your usual burn by now is each past day's total scaled to the hour. "
            : ""}
          Health Connect sends one running total for burned, not when you burned it, so it's drawn
          as a steady climb.
        </p>
      </div>
    </Sheet>
  );
}
