// Today's "last night" card (FOOD_TRACKER_PLAN.md F5; mock docs/mocks/food-tracker/health-tabs,
// direction A; set against the 7 nights before since "Today, direction A",
// docs/mocks/food-tracker/today/dir-a.html): time asleep, the longest session's stages as one
// bar with bed and wake under it, and the day's resting heart rate below. Read only: the watch rewrites a night on every sync, so a fix here
// would be overwritten. Hidden until the phone has sent either.

import { clockTime, minutesText } from "./format";
import type { Night, SleepStage } from "./types";

/** The bar's four bands: Health Connect's eight stages folded the way the box sums them. */
export const BAND: Record<SleepStage, "awake" | "light" | "deep" | "rem"> = {
  awake: "awake",
  out_of_bed: "awake",
  awake_in_bed: "awake",
  sleeping: "light",
  light: "light",
  unknown: "light",
  deep: "deep",
  rem: "rem",
};

export function SleepCard({
  sleep,
  restingBpm,
  asleepAvg7 = null,
  restingAvg7 = null,
  isToday,
  onCheckAgain,
  onOpen,
  onHeart,
}: {
  sleep: Night | null;
  restingBpm: number | null;
  /** The 7 nights and resting rates before this day; null with none to compare. */
  asleepAvg7?: number | null;
  restingAvg7?: number | null;
  isToday: boolean;
  /** Set when the phone syncs sleep: today with no night yet says so instead of hiding, since
   *  the watch hands last night to Health Connect some time after waking. */
  onCheckAgain?: (() => void) | undefined;
  /** Opens the night's stage lanes (SleepNight). */
  onOpen?: (() => void) | undefined;
  /** Opens the day's heart rate by the minute (HeartDaySheet). */
  onHeart?: (() => void) | undefined;
}) {
  const waiting = !sleep && isToday && onCheckAgain !== undefined;
  if (!sleep && restingBpm === null && !waiting) return null;
  const first = sleep?.stages[0];
  const span = sleep?.stages.length
    ? Date.parse(sleep.stages.at(-1)?.end ?? "") - Date.parse(first?.start ?? "")
    : 0;
  return (
    <section className="food-card food-pad food-sleep" aria-label="Sleep and heart rate">
      {sleep && (
        <>
          {onOpen && sleep.stages.length > 0 && (
            // Stretched over the whole card: the card is the target, its text stays text.
            <button type="button" className="food-sleep-open" onClick={onOpen}>
              <span>
                See the night <span aria-hidden="true">›</span>
              </span>
            </button>
          )}
          <span className="food-lab">{isToday ? "Last night" : "That night"}</span>
          <span className="food-sleep-top">
            <span className="food-mid">
              {minutesText(sleep.asleep_min)}
              <small>asleep</small>
            </span>
            {asleepAvg7 !== null && (
              <span className="food-sleep-cmp">
                {sleep.asleep_min >= asleepAvg7 ? "+" : "−"}
                {minutesText(Math.abs(Math.round(sleep.asleep_min - asleepAvg7)))} vs 7-day
              </span>
            )}
          </span>
          {span > 0 && (
            <div className="food-stages" role="img" aria-label={stagesLabel(sleep)}>
              {sleep.stages.map((st) => {
                const w = (Date.parse(st.end) - Date.parse(st.start)) / span;
                return (
                  <i
                    key={st.start}
                    className={`food-stage food-stage-${BAND[st.stage]}`}
                    style={{ flexGrow: Math.max(0, w) }}
                  />
                );
              })}
            </div>
          )}
          <span className="food-ends">
            <span>{clockTime(sleep.start_at)}</span>
            <span>{clockTime(sleep.end_at)}</span>
          </span>
          {(sleep.deep_min > 0 || sleep.rem_min > 0 || sleep.light_min > 0) && (
            <span className="food-stage-key">
              <span>
                <i className="food-stage food-stage-deep" /> Deep {minutesText(sleep.deep_min)}
              </span>
              <span>
                <i className="food-stage food-stage-light" /> Light {minutesText(sleep.light_min)}
              </span>
              <span>
                <i className="food-stage food-stage-rem" /> REM {minutesText(sleep.rem_min)}
              </span>
              {sleep.awake_min > 0 && (
                <span>
                  <i className="food-stage food-stage-awake" /> Awake {minutesText(sleep.awake_min)}
                </span>
              )}
            </span>
          )}
        </>
      )}
      {waiting && (
        <>
          <span className="food-lab">Last night</span>
          <p className="food-sleep-wait">
            Not in from your watch yet. It usually arrives a little after you wake.
          </p>
          <button type="button" className="food-btn" onClick={onCheckAgain}>
            Check again
          </button>
        </>
      )}
      {restingBpm !== null && (
        <span className="food-resting">
          Resting heart rate <b>{restingBpm} bpm</b>
          {restingAvg7 !== null && ` · 7-day ${Math.round(restingAvg7)}`}
        </span>
      )}
      {restingBpm !== null && onHeart && (
        <button type="button" className="ft-heart" onClick={onHeart}>
          See the day's heart rate ›
        </button>
      )}
    </section>
  );
}

function stagesLabel(n: Night): string {
  return `Stages: deep ${minutesText(n.deep_min)}, light ${minutesText(n.light_min)}, REM ${minutesText(n.rem_min)}, awake ${minutesText(n.awake_min)}`;
}
