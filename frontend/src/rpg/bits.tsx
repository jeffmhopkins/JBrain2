// Small pieces the RPG's screens share: action dots, a clock chip, an error's words.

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
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="8" cy="8" r="7" />
        <path d={clockPie(filled, segments)} />
      </svg>
      {name}
      <span className="rpg-clock-n">
        {filled}/{segments}
      </span>
    </span>
  );
}
