// Today's weight as a slim row (FOOD_TRACKER_PLAN.md "Today, direction A"; mock
// docs/mocks/food-tracker/today/dir-a.html): the day's weigh-in and its time on the left, the
// 7-day average and how today sits against it on the right. Opens the weight sheet. A day with no
// weigh-in shows the last one before it and how long before (owner, 2026-12-29: "Weight should show
// last weigh in, and how long ago if not today"); never a later one, which that day couldn't know.

import { localHHMM, shortClock, weighInAge, weightText } from "./format";
import type { WeightEntry } from "./types";

/** "level", or today against the average to a tenth ("+0.4"). */
function against(value: number, avg: number): string {
  const d = Math.round((value - avg) * 10) / 10;
  if (d === 0) return "level";
  return `${d > 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}`;
}

export function WeightRow({
  weight,
  latest = null,
  day,
  today,
  avg7,
  onOpen,
}: {
  weight: WeightEntry | null;
  /** The newest weigh-in on or before `day`, shown when the day has none. */
  latest?: WeightEntry | null;
  day: string;
  today: string;
  avg7: number | null;
  onOpen: () => void;
}) {
  const shown = weight ?? latest;
  const old = !weight && shown !== null;
  const when = shown
    ? old
      ? weighInAge(shown.measured_at, day, today)
      : shortClock(localHHMM(shown.measured_at))
    : null;
  return (
    <button
      type="button"
      className={`food-card fw-row${shown ? "" : " fw-none"}${old ? " fw-old" : ""}`}
      onClick={onOpen}
      aria-label={shown ? undefined : "Weight: not weighed yet"}
    >
      <span className="fw-left">
        <span className="food-lab">Weight{when ? ` · ${when}` : ""}</span>
        {shown ? (
          <span className="fw-v">
            {weightText(shown.value)}
            <small>{shown.unit}</small>
          </span>
        ) : (
          <span className="fw-v fw-dash">—</span>
        )}
      </span>
      <span className="fw-u">
        {weight && avg7 !== null
          ? `7-day avg ${weightText(avg7)} · ${against(weight.value, avg7)}`
          : old
            ? avg7 !== null
              ? `7-day avg ${weightText(avg7)}`
              : ""
            : weight
              ? ""
              : "not weighed yet"}
      </span>
    </button>
  );
}
