// Today's hero (FOOD_TRACKER_PLAN.md "Today, direction A"; binding mock
// docs/mocks/food-tracker/today/dir-a.html): eaten and burned as two glowing arcs on one scale,
// each over the owner's own usual range from his last 7 days (the shade) with a tick at its
// average, and the difference between them in the middle. Never a goal: the only yardstick is
// his own week, at this hour on a live day and whole days looking back.

import { type ReactNode, useId } from "react";
import { kcalText, shortClock } from "./format";
import type { Typical } from "./types";

const C = 86;
const A0 = Math.PI * 0.75;
const SWEEP = Math.PI * 1.5;
const BURNED_R = 78;
const EATEN_R = 56;

function arc(r: number, a0: number, a1: number): string {
  const p = (a: number) => [C + r * Math.cos(a), C + r * Math.sin(a)] as const;
  const [x0, y0] = p(a0);
  const [x1, y1] = p(a1);
  const large = a1 - a0 > Math.PI ? 1 : 0;
  return `M${x0.toFixed(2)},${y0.toFixed(2)}A${r},${r} 0 ${large} 1 ${x1.toFixed(2)},${y1.toFixed(2)}`;
}

/** One lane: its empty track, the usual range shaded, the figure glowing, the average's tick. */
function Lane({
  r,
  tone,
  value,
  typical,
  angle,
  glow,
}: {
  r: number;
  tone: "eaten" | "burned";
  value: number | null;
  typical: Typical | null;
  angle: (v: number) => number;
  glow: string;
}) {
  const p = (a: number, rr: number) => [C + rr * Math.cos(a), C + rr * Math.sin(a)] as const;
  const tick = typical ? angle(typical.avg) : null;
  return (
    <g className={`fe-lane fe-${tone}`}>
      <path className="fe-track" d={arc(r, A0, A0 + SWEEP)} />
      {typical && (
        <path
          className="fe-range"
          d={arc(r, angle(typical.lo), Math.max(angle(typical.lo) + 0.02, angle(typical.hi)))}
        />
      )}
      {value !== null && value > 0 ? (
        <>
          <path
            className="fe-glow"
            d={arc(r, A0, Math.max(A0 + 0.001, angle(value)))}
            filter={`url(#${glow})`}
          />
          <path className="fe-val" d={arc(r, A0, Math.max(A0 + 0.001, angle(value)))} />
        </>
      ) : (
        <circle className="fe-dot" cx={p(A0, r)[0]} cy={p(A0, r)[1]} r={3.5} />
      )}
      {tick !== null && (
        <line
          className="fe-tick"
          x1={p(tick, r - 9)[0]}
          y1={p(tick, r - 9)[1]}
          x2={p(tick, r + 9)[0]}
          y2={p(tick, r + 9)[1]}
        />
      )}
    </g>
  );
}

/** "usual by 11:17a 274", "7-day avg 2,279", or why there is nothing to set it against. */
function usualLine(t: Typical | null, at: string | null, burned: boolean): ReactNode {
  if (!t) return "no week to compare yet";
  if (!burned && at && t.avg < 20) return "usually nothing yet";
  const lead = at ? `usual by ${shortClock(at)}` : `${t.days}-day avg`;
  return (
    <>
      {lead} <b>{kcalText(t.avg)}</b>
    </>
  );
}

export function EnergyCard({
  eaten,
  burned,
  protein,
  typicalEaten,
  typicalBurned,
  typicalAt,
  isToday,
}: {
  eaten: number;
  /** Null with no Health Connect figure for the day: the burned lane stays empty, said so. */
  burned: number | null;
  protein: number;
  typicalEaten: Typical | null;
  typicalBurned: Typical | null;
  /** The owner's local "HH:MM" the usual is taken at; null compares whole days. */
  typicalAt: string | null;
  isToday: boolean;
}) {
  const glow = `fe${useId().replace(/:/g, "")}`;
  const max =
    Math.max(
      burned ?? 0,
      typicalBurned?.hi ?? 0,
      eaten,
      typicalEaten?.hi ?? 0,
      // A morning with nothing yet still draws a ring, not a full one.
      1,
    ) * 1.08;
  const angle = (v: number) => A0 + Math.min(1, Math.max(0, v / max)) * SWEEP;
  const net = burned === null ? null : burned - eaten;
  const days = Math.max(typicalEaten?.days ?? 0, typicalBurned?.days ?? 0);
  const label =
    net === null
      ? `Eaten ${kcalText(eaten)} kcal`
      : `Eaten ${kcalText(eaten)} kcal, burned ${kcalText(burned)} kcal`;
  return (
    <section
      className="food-card fe-card"
      aria-label={isToday ? "Energy today" : "Energy that day"}
    >
      <div className="fe-head">
        <span className="food-lab">{isToday ? "Energy today" : "Energy that day"}</span>
        {burned !== null && (
          <span className="fe-src">{isToday ? "Health Connect · live" : "complete"}</span>
        )}
      </div>
      <div className="fe-row">
        <div className="fe-ring">
          <svg viewBox="0 0 172 172" role="img" aria-label={label}>
            <defs>
              <filter id={glow} x="-30%" y="-30%" width="160%" height="160%">
                <feGaussianBlur stdDeviation="5" />
              </filter>
            </defs>
            <Lane
              r={BURNED_R}
              tone="burned"
              value={burned}
              typical={typicalBurned}
              angle={angle}
              glow={glow}
            />
            <Lane
              r={EATEN_R}
              tone="eaten"
              value={eaten}
              typical={typicalEaten}
              angle={angle}
              glow={glow}
            />
          </svg>
          <div className="fe-ctr">
            {net === null ? (
              <>
                <small>{isToday ? "so far" : "the day"}</small>
                <b>{kcalText(eaten)}</b>
                <small>kcal eaten</small>
              </>
            ) : eaten === 0 && isToday ? (
              <>
                <small>so far</small>
                <b>{kcalText(burned)}</b>
                <small>burned, nothing eaten yet</small>
              </>
            ) : (
              <>
                <small>{isToday ? "so far" : "the day"}</small>
                <b>{kcalText(Math.abs(net))}</b>
                <small>more {net >= 0 ? "burned than eaten" : "eaten than burned"}</small>
              </>
            )}
          </div>
        </div>
        <div className="fe-side">
          <div className="fe-stat fe-eaten">
            <span className="fe-l">
              <span className="fe-pip" aria-hidden="true" />
              Eaten
            </span>
            <span className="fe-v">
              {kcalText(eaten)}
              <small>kcal</small>
            </span>
            <span className="fe-u">{usualLine(typicalEaten, typicalAt, false)}</span>
          </div>
          <div className="fe-stat fe-burned">
            <span className="fe-l">
              <span className="fe-pip" aria-hidden="true" />
              Burned
            </span>
            <span className="fe-v">
              {burned === null ? "–" : kcalText(burned)}
              <small>kcal</small>
            </span>
            <span className="fe-u">
              {burned === null
                ? "not sent from Health Connect"
                : usualLine(typicalBurned, typicalAt, true)}
            </span>
          </div>
        </div>
      </div>
      <div className="fe-foot">
        <span>
          {days > 0
            ? `tick = your ${days}-day avg · shade = its range${typicalBurned?.scaled ? " · burned scaled to the hour" : ""}`
            : "Your own week shows here once there is one"}
        </span>
        {protein > 0 && <span>{Math.round(protein)} g protein</span>}
      </div>
    </section>
  );
}
