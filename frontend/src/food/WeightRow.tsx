// Today's weight as a slim row (FOOD_TRACKER_PLAN.md "Today, direction A"; mock
// docs/mocks/food-tracker/today/dir-a.html): the day's weigh-in and its time on the left, the
// 7-day average and how today sits against it on the right. Opens the weight sheet.

import { localHHMM, shortClock, weightText } from "./format";
import type { WeightEntry } from "./types";

/** "level", or today against the average to a tenth ("+0.4"). */
function against(value: number, avg: number): string {
  const d = Math.round((value - avg) * 10) / 10;
  if (d === 0) return "level";
  return `${d > 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}`;
}

export function WeightRow({
  weight,
  avg7,
  onOpen,
}: {
  weight: WeightEntry | null;
  avg7: number | null;
  onOpen: () => void;
}) {
  return (
    <button
      type="button"
      className={`food-card fw-row${weight ? "" : " fw-none"}`}
      onClick={onOpen}
      aria-label={weight ? undefined : "Weight: not weighed yet"}
    >
      <span className="fw-left">
        <span className="food-lab">
          Weight{weight ? ` · ${shortClock(localHHMM(weight.measured_at))}` : ""}
        </span>
        {weight ? (
          <span className="fw-v">
            {weightText(weight.value)}
            <small>{weight.unit}</small>
          </span>
        ) : (
          <span className="fw-v fw-dash">—</span>
        )}
      </span>
      <span className="fw-u">
        {weight && avg7 !== null
          ? `7-day avg ${weightText(avg7)} · ${against(weight.value, avg7)}`
          : weight
            ? ""
            : "not weighed yet"}
      </span>
    </button>
  );
}
