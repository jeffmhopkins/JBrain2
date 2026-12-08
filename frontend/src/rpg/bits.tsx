// Small pieces the RPG's screens share: action dots, a clock chip, a meter, the option row
// every picker uses, an error's words.

import type { ReactNode } from "react";
import { CheckIcon, ChevronRightIcon } from "../components/icons";
import { clockPie } from "./game";

export function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** An action's rating as three dots. */
export function Dots({ n }: { n: number }) {
  return (
    <span className="rpg-dots" role="img" aria-label={`${n} of 3`}>
      {[0, 1, 2].map((i) => (
        <span key={i} className={i < n ? "on" : ""} />
      ))}
    </span>
  );
}

/** A clock's fill as a pie, on its own. */
export function ClockPie({ filled, segments }: { filled: number; segments: number }) {
  return (
    <svg className="rpg-pie" viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="7" />
      <path d={clockPie(filled, segments)} />
    </svg>
  );
}

/** A clock as a pie with its name and fill. */
export function ClockChip({
  name,
  filled,
  segments,
}: {
  name: string;
  filled: number;
  segments: number;
}) {
  return (
    <span className="rpg-clock">
      <ClockPie filled={filled} segments={segments} />
      {name}
      <span className="rpg-clock-n">
        {filled}/{segments}
      </span>
    </span>
  );
}

/** A track's fill as a thin bar; the numbers beside it carry the reading. */
export function Meter({ value, max, ready }: { value: number; max: number; ready?: boolean }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return (
    <span className={`rpg-meter${ready ? " ready" : ""}`} aria-hidden="true">
      <span style={{ width: `${pct}%` }} />
    </span>
  );
}

/** One option in a picker. A choice that stays picked (`on` set) shows a check; one that
 *  goes somewhere shows a chevron. Every picker in the RPG uses it, so choosing reads the
 *  same everywhere: a bordered row, steel when picked. */
export function PickRow({
  lead,
  t,
  f,
  end,
  on,
  go,
  disabled,
  onClick,
}: {
  lead?: ReactNode;
  t: ReactNode;
  f?: ReactNode;
  end?: ReactNode;
  /** Picked (true), pickable (false), or a row that isn't a choice of one (undefined). */
  on?: boolean;
  /** The row leads on to a sheet or screen. */
  go?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={`rpg-pick${on ? " on" : ""}`}
      aria-pressed={on}
      disabled={disabled}
      onClick={onClick}
    >
      {lead}
      <span className="rpg-grow">
        <span className="rpg-t">{t}</span>
        {f && <span className="rpg-f">{f}</span>}
      </span>
      {end}
      {on !== undefined && (
        <span className={`rpg-radio${on ? " on" : ""}`} aria-hidden="true">
          {on && <CheckIcon size={12} />}
        </span>
      )}
      {go && <ChevronRightIcon size={16} />}
    </button>
  );
}

/** A character's face for a row: the portrait if there is one, else the initial. */
export function Face({ name, src, gm }: { name: string; src?: string | null; gm?: boolean }) {
  return src ? (
    <img className="rpg-portrait sm" src={src} alt="" />
  ) : (
    <span className={`rpg-av${gm ? " gm" : ""}`} aria-hidden="true">
      {name.charAt(0).toUpperCase()}
    </span>
  );
}
