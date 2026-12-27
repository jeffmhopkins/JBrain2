// Today's hero (owner's pick 2026-12-27, "A goes into B"; mock
// docs/mocks/food-tracker/energy-today/index.html): burned and eaten as two bars on one scale,
// so the longer one wins at a glance and the gap between them is said in words. Eaten is split
// by meal, so the big meal reads as the big block. Each bar has the owner's own usual range from
// his last 7 days shaded behind it with a tick at its average. Never a goal: the only yardstick
// is his own week, at this hour on a live day and whole days looking back. Tapping the card
// opens the same day drawn since midnight (EnergyDay).

import type { CSSProperties, ReactNode } from "react";
import { kcalText, shortClock } from "./format";
import type { Typical } from "./types";

/** Under this, the two figures are the same day as far as a watch's estimate can tell. */
export const EVEN_KCAL = 50;

/** "1,930 more burned than eaten", "Even", or what there is when one side is missing. */
export function energyHeadline(
  eaten: number,
  burned: number | null,
  isToday: boolean,
): { big: string; tone: "burned" | "eaten" | null; rest: string } {
  const when = isToday ? "so far" : "that day";
  if (burned === null) return { big: kcalText(eaten), tone: null, rest: `kcal eaten ${when}` };
  if (eaten === 0 && isToday)
    return { big: kcalText(burned), tone: null, rest: "burned, nothing eaten yet" };
  const net = burned - eaten;
  if (Math.abs(net) < EVEN_KCAL)
    return {
      big: "Even",
      tone: null,
      rest: `${when}, within ${kcalText(Math.max(1, Math.abs(net)))} kcal`,
    };
  return {
    big: kcalText(Math.abs(net)),
    tone: net > 0 ? "burned" : "eaten",
    rest: `more ${net > 0 ? "burned than eaten" : "eaten than burned"} ${when}`,
  };
}

/** "usual by 11:17a 274", "7-day avg 2,279", or why there is nothing to set it against. */
export function usualLine(t: Typical | null, at: string | null, burned: boolean): ReactNode {
  if (!t) return "no week to compare yet";
  if (!burned && at && t.avg < 20) return "usually nothing yet";
  const lead = at ? `usual by ${shortClock(at)}` : `${t.days}-day avg`;
  return (
    <>
      {lead} <b>{kcalText(t.avg)}</b>
    </>
  );
}

const pct = (v: number, max: number) => `${(Math.min(1, Math.max(0, v / max)) * 100).toFixed(2)}%`;

/** One bar: its empty track, the usual range shaded, the figure glowing, the average's tick. */
function Bar({
  tone,
  value,
  typical,
  max,
  parts,
}: {
  tone: "eaten" | "burned";
  value: number | null;
  typical: Typical | null;
  max: number;
  /** Eaten only: each meal's kcal in order, drawn as its own block. */
  parts?: number[];
}) {
  const blocks = parts?.filter((k) => k > 0) ?? [];
  return (
    <div className={`fe-bar fe-${tone}`}>
      {typical && typical.hi > 0 && (
        <span
          className="fe-range"
          style={{ left: pct(typical.lo, max), width: pct(typical.hi - typical.lo, max) }}
        />
      )}
      {value !== null && value > 0 && (
        <span className="fe-fill" style={{ width: pct(value, max) }}>
          {blocks.length > 1 ? (
            blocks.map((k, i) => (
              <span
                // Meals don't reorder within a day, so position is a stable key.
                // biome-ignore lint/suspicious/noArrayIndexKey: see above
                key={i}
                className="fe-part"
                style={{ flexGrow: k } as CSSProperties}
              />
            ))
          ) : (
            <span className="fe-part" style={{ flexGrow: 1 }} />
          )}
        </span>
      )}
      {typical && typical.avg > 0 && (
        <span className="fe-tick" style={{ left: pct(typical.avg, max) }} />
      )}
    </div>
  );
}

export function EnergyCard({
  eaten,
  burned,
  protein,
  meals = [],
  typicalEaten,
  typicalBurned,
  typicalAt,
  isToday,
  onOpen,
}: {
  eaten: number;
  /** Null with no Health Connect figure for the day: the burned bar stays empty, said so. */
  burned: number | null;
  protein: number;
  /** Each counted meal's kcal in the order eaten, for the eaten bar's blocks. */
  meals?: number[];
  typicalEaten: Typical | null;
  typicalBurned: Typical | null;
  /** The owner's local "HH:MM" the usual is taken at; null compares whole days. */
  typicalAt: string | null;
  isToday: boolean;
  /** Opens the day since midnight (EnergyDay). */
  onOpen?: (() => void) | undefined;
}) {
  const max =
    Math.max(
      burned ?? 0,
      typicalBurned?.hi ?? 0,
      eaten,
      typicalEaten?.hi ?? 0,
      // A morning with nothing yet still draws a scale, not two full bars.
      1,
    ) * 1.04;
  const head = energyHeadline(eaten, burned, isToday);
  const days = Math.max(typicalEaten?.days ?? 0, typicalBurned?.days ?? 0);
  const lo = Math.min(eaten, burned ?? 0);
  const hi = Math.max(eaten, burned ?? 0);
  // The overhang is only worth a bracket when both sides exist and it's wide enough to read.
  const gap = burned !== null && eaten > 0 && hi - lo >= EVEN_KCAL && (hi - lo) / max > 0.06;
  return (
    <section
      className="food-card fe-card"
      aria-label={isToday ? "Energy today" : "Energy that day"}
    >
      {onOpen && (
        // Stretched over the whole card: the card is the target, its text stays text.
        <button type="button" className="fe-open" onClick={onOpen} aria-label="See the day" />
      )}
      <div className="fe-head">
        <span className="food-lab">{isToday ? "Energy today" : "Energy that day"}</span>
        {burned !== null && (
          <span className="fe-src">{isToday ? "Health Connect · live" : "complete"}</span>
        )}
      </div>
      <div className="fe-hero">
        <b className={head.tone ? `fe-net fe-net-${head.tone}` : "fe-net"}>{head.big}</b>
        <span>{head.rest}</span>
      </div>
      <div className="fe-bars">
        <div className="fe-row fe-burned">
          <div className="fe-l">
            <span>
              <span className="fe-pip" aria-hidden="true" />
              Burned <b>{burned === null ? "–" : kcalText(burned)}</b>
            </span>
            <span className="fe-u">
              {burned === null
                ? "not sent from Health Connect"
                : usualLine(typicalBurned, typicalAt, true)}
            </span>
          </div>
          <Bar tone="burned" value={burned} typical={typicalBurned} max={max} />
        </div>
        <div className="fe-row fe-eaten">
          <div className="fe-l">
            <span>
              <span className="fe-pip" aria-hidden="true" />
              Eaten <b>{kcalText(eaten)}</b>
            </span>
            <span className="fe-u">{usualLine(typicalEaten, typicalAt, false)}</span>
          </div>
          <Bar tone="eaten" value={eaten} typical={typicalEaten} max={max} parts={meals} />
        </div>
        {gap && (
          <div className="fe-gap">
            <span className="fe-brace" style={{ left: pct(lo, max), width: pct(hi - lo, max) }} />
            <span
              className="fe-gap-text"
              // Under the brace: from its left end while there's room, else against the right.
              style={lo / max < 0.55 ? { left: pct(lo, max) } : { right: 0 }}
            >
              {(burned ?? 0) > eaten ? "burned" : "ate"} {kcalText(hi - lo)} more
            </span>
          </div>
        )}
      </div>
      <div className="fe-foot">
        <span>
          {days > 0
            ? `tick = your ${days}-day usual · shade = its range${typicalBurned?.scaled ? " · burned scaled to the hour" : ""}`
            : "Your own week shows here once there is one"}
        </span>
        {protein > 0 && <span>{Math.round(protein)} g protein</span>}
      </div>
    </section>
  );
}
