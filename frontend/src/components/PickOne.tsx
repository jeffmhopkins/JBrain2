// The app's one pick-one control (DESIGN.md "Pick-one control"): a joined, equal-width
// bar, the picked segment tinted, as the chat panel's Reasoning row first drew it (owner
// 2026-12-23: "the reasoning level in the component that I like … a lot of the other ones
// with random pills"). Filters that toggle on their own and buttons that act stay chips.

import type { ReactNode } from "react";

export interface PickOption<K extends string> {
  key: K;
  label: ReactNode;
  /** A quieter second line under the label, such as "(default)". */
  sub?: ReactNode;
  /** Picked, it tints as a danger (Delete it) rather than the accent. */
  warn?: boolean;
  disabled?: boolean;
  title?: string;
}

/** Past this many the bar can't fit a phone's width, so it folds into rows of three. */
const ONE_ROW_MAX = 5;

export function PickOne<K extends string>({
  label,
  options,
  value,
  onPick,
  className,
  describedBy,
  repick = false,
}: {
  /** The group's accessible name: what is being picked. */
  label: string;
  options: PickOption<K>[];
  value: K | null;
  onPick: (key: K) => void;
  className?: string;
  /** The id of a line under the bar that says what the pick means. */
  describedBy?: string;
  /** Let a tap on the picked option reach onPick too, for a caller where it still acts
   * (it picks the model a pool belongs to, or clears an override back to the default). */
  repick?: boolean;
}): ReactNode {
  const grid = options.length > ONE_ROW_MAX;
  return (
    <fieldset
      aria-label={label}
      aria-describedby={describedBy}
      className={`seg-row pick-one${grid ? " pick-one-grid" : ""}${className ? ` ${className}` : ""}`}
    >
      {options.map((o) => {
        const on = o.key === value;
        return (
          <button
            key={o.key}
            type="button"
            className={`seg${on ? " seg-on" : ""}${o.warn ? " pick-one-warn" : ""}`}
            aria-pressed={on}
            disabled={o.disabled}
            title={o.title}
            onClick={() => {
              if (!on || repick) onPick(o.key);
            }}
          >
            <span className="pick-one-label">{o.label}</span>
            {/* The space keeps the accessible name "High (default)"; a flex column drops it. */}
            {o.sub != null && " "}
            {o.sub != null && <span className="pick-one-sub">{o.sub}</span>}
          </button>
        );
      })}
    </fieldset>
  );
}
