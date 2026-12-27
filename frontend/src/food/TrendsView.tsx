// Trends (mock docs/mocks/food-tracker/trends.html; F4 health-tabs/dir-a-cards.html): the
// weight's 7-day average over weigh-in dots and calories as daily bars under each week's
// average, on one time axis, with a tap cursor whose readout says what that day held, and two
// plain stats, and from F5 the hours asleep on the same axis. The Food screen's Trends tab; Back
// (the gesture) returns to Today.

import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { CaloriesChart, SleepChart, WeightChart } from "./TrendCharts";
import { dayTitle, kcalText, localDate, minutesText, tzOffsetMinutes, weightText } from "./format";
import type { BurnedSync } from "./healthConnect";
import {
  DAILY_BARS_MAX,
  SPANS,
  type Span,
  burnedAverage,
  daysLogged,
  kcalAverage,
  proteinAverage,
  shortDate,
  sleepAverage,
  weightChange,
} from "./trends";
import type { FoodTrends } from "./types";

export function TrendsView({
  onBack,
  health,
  refresh = 0,
}: {
  onBack: () => void;
  /** Bumped by each Health Connect sync the box took: the span is read again. */
  refresh?: number | undefined;
  /** The phone's Health Connect sync, so a prompt put away on Today can still be taken up here. */
  health?: BurnedSync | undefined;
}) {
  useBackLayer(onBack);
  const [span, setSpan] = useState<Span>(SPANS[2]);
  const [data, setData] = useState<{ days: number; trends: FoodTrends } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  // Turning Health Connect on brings days the last read didn't have.
  const healthOn = health?.state === "on";

  // biome-ignore lint/correctness/useExhaustiveDependencies: `reloads`, `refresh` and `healthOn` ask for the same span again.
  useEffect(() => {
    let gone = false;
    setError(null);
    api
      .foodTrends(span.days, tzOffsetMinutes())
      .then((trends) => {
        if (!gone) setData({ days: span.days, trends });
      })
      .catch((e: unknown) => {
        if (!gone) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      gone = true;
    };
  }, [span, reloads, refresh, healthOn]);

  const today = localDate();
  const t = data?.days === span.days ? data.trends : null;

  return (
    <>
      <fieldset className="seg-row ft-spans" aria-label="Span">
        {SPANS.map((s) => (
          <button
            key={s.label}
            type="button"
            aria-pressed={span.days === s.days}
            className={`seg${span.days === s.days ? " seg-on" : ""}`}
            onClick={() => setSpan(s)}
          >
            {s.label}
          </button>
        ))}
      </fieldset>
      {error ? (
        <div className="food-card food-pad food-error" role="alert">
          <p>Couldn't load trends — {error}</p>
          <button type="button" className="food-btn" onClick={() => setReloads((n) => n + 1)}>
            Try again
          </button>
        </div>
      ) : t ? (
        <Body
          trends={t}
          span={span}
          today={today}
          onCleared={() => setReloads((n) => n + 1)}
          health={health}
        />
      ) : null}
    </>
  );
}

function Body({
  trends,
  span,
  today,
  onCleared,
  health,
}: {
  trends: FoodTrends;
  span: Span;
  today: string;
  onCleared: () => void;
  health: BurnedSync | undefined;
}) {
  const burned = burnedAverage(trends.days, today);
  const anyBurned = trends.days.some((d) => d.burned_kcal != null);
  const slept = sleepAverage(trends.days);
  const dates = trends.days.map((d) => d.date);
  const last = trends.weight_avg7.at(-1);
  const change = weightChange(trends.weight_avg7);
  const kcal = kcalAverage(trends.days, today);
  const protein = proteinAverage(trends.days, today);
  const daily = trends.days.length <= DAILY_BARS_MAX;
  const [cursor, setCursor] = useState<number | null>(null);
  const picked = cursor === null ? null : trends.days[cursor];
  return (
    <>
      {picked ? (
        <output className="ft-readout" aria-live="polite">
          <b>{dayTitle(picked.date, today)}</b>
          {slept !== null && (
            <span>
              {picked.asleep_min != null ? `Slept ${minutesText(picked.asleep_min)}` : "No night"}
            </span>
          )}
          <span>
            Eaten {picked.kcal === null ? "–" : kcalText(picked.kcal)}
            {picked.burned_kcal != null ? ` · burned ${kcalText(picked.burned_kcal)}` : ""}
          </span>
          <span>{weightOn(trends, picked.date)}</span>
        </output>
      ) : (
        <p className="ft-readout-hint">Tap a chart to read one day</p>
      )}
      <section className="food-card food-pad ft-card" aria-label="Weight">
        <div className="ft-head">
          <div className="food-grow">
            <span className="food-lab">Weight</span>
            {last ? (
              <span className="food-mid">
                {weightText(last.value)}
                <small>{trends.unit} · 7-day avg</small>
              </span>
            ) : (
              <span className="food-weight-none">No weigh-ins in this span</span>
            )}
          </div>
          {change && (
            <div className="ft-change">
              <span>
                {change.delta > 0 ? "+" : change.delta < 0 ? "−" : ""}
                {weightText(Math.abs(change.delta))} {trends.unit}
              </span>
              <span className="ft-since">since {shortDate(change.since)}</span>
            </div>
          )}
        </div>
        {trends.weights.length > 0 && (
          <>
            <WeightChart
              dates={dates}
              weights={trends.weights}
              avg={trends.weight_avg7}
              cursor={cursor}
              onCursor={setCursor}
            />
            <div className="ft-legend">
              <span>
                <i className="ft-key ft-key-avg" />
                7-day average
              </span>
              <span>
                <i className="ft-key ft-key-dot" />
                Daily weigh-in
              </span>
            </div>
          </>
        )}
      </section>

      <section className="food-card food-pad ft-card" aria-label="Calories">
        <div className="ft-head">
          <div className="food-grow">
            <span className="food-lab">Calories</span>
            {kcal !== null ? (
              <span className="food-mid">
                {kcalText(kcal)}
                <small>kcal · daily avg, {span.words}</small>
              </span>
            ) : (
              <span className="food-weight-none">No meals estimated in this span</span>
            )}
            {burned !== null && (
              <span className="ft-sub">Burned {kcalText(burned)} kcal · daily avg</span>
            )}
          </div>
        </div>
        {(kcal !== null || anyBurned) && (
          <>
            <CaloriesChart days={trends.days} today={today} cursor={cursor} onCursor={setCursor} />
            <div className="ft-legend">
              <span>
                <i className="ft-key ft-key-bar" />
                {daily ? "Each day" : "Each week's average"}
              </span>
              {daily && (
                <>
                  <span>
                    <i className="ft-key ft-key-step" />
                    Week's average
                  </span>
                  <span className="ft-faded">Today so far is faded</span>
                </>
              )}
              {anyBurned && (
                <span>
                  <i className="ft-key ft-key-burned" />
                  Burned · Health Connect
                </span>
              )}
            </div>
          </>
        )}
      </section>

      {slept !== null && (
        <section className="food-card food-pad ft-card" aria-label="Sleep">
          <div className="ft-head">
            <div className="food-grow">
              <span className="food-lab">Sleep</span>
              <span className="food-mid">
                {minutesText(slept)}
                <small>asleep · nightly avg, {span.words}</small>
              </span>
            </div>
          </div>
          <SleepChart days={trends.days} today={today} cursor={cursor} onCursor={setCursor} />
          <div className="ft-legend">
            <span>
              <i className="ft-key ft-key-sleep" />
              {daily ? "Each night" : "Each week's average"} · Health Connect
            </span>
          </div>
        </section>
      )}

      <div className="ft-stats">
        <div className="ft-stat">
          <b>{protein === null ? "–" : `${Math.round(protein)} g`}</b>
          <span>protein / day</span>
        </div>
        <div className="ft-stat">
          <b>
            {daysLogged(trends.days)} of {trends.days.length}
          </b>
          <span>days logged</span>
        </div>
      </div>
      {health?.state === "off" && (
        <div className="ft-hc">
          <button
            type="button"
            className="food-btn food-btn-primary"
            onClick={() => void health.connect()}
          >
            Connect Health Connect
          </button>
          {health.refused && (
            <p className="ft-hc-hint">
              If nothing opens, allow it in Health Connect → App permissions → JBrain.
            </p>
          )}
        </div>
      )}
      {health?.state === "on" && health.more !== "none" && (
        <div className="ft-hc">
          <button type="button" className="food-btn" onClick={() => void health.allowMore()}>
            Allow more health data
          </button>
          {health.moreRefused && (
            <p className="ft-hc-hint">
              If nothing opens, allow it in Health Connect → App permissions → JBrain.
            </p>
          )}
        </div>
      )}
      {health?.held.length ? <ReadYear health={health} /> : null}
      {anyBurned && (
        <ClearType
          label="Clear calories burned"
          clear={() => api.foodClearBurned()}
          onCleared={onCleared}
        />
      )}
      {slept !== null && (
        <ClearType label="Clear sleep" clear={() => api.foodClearSleep()} onCleared={onCleared} />
      )}
    </>
  );
}

/** Reads the watch's past year from Health Connect again, every type the phone holds: for a
 *  first read that came back short. Says what it saved, since a phone without the history
 *  permission (or a Health Connect that holds no more) answers with nothing new. */
function ReadYear({ health }: { health: BurnedSync }) {
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState(false);
  return (
    <>
      <button
        type="button"
        className="ft-clear"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setAsked(true);
          health
            .rereadYear()
            .catch(() => undefined)
            .finally(() => setBusy(false));
        }}
      >
        {busy ? "Reading the past year…" : "Read the past year again"}
      </button>
      {asked && !busy && health.yearSaved !== null && (
        <p className="ft-hc-hint" role="status">
          {health.yearSaved === 0
            ? "Health Connect had nothing older to add."
            : `Saved ${health.yearSaved} more from Health Connect.`}
        </p>
      )}
    </>
  );
}

/** Every row of one Health Connect type the box holds, behind the house two-tap arm. The phone
 *  sends the last 30 days again on its next sync unless Health Connect's permission is off. */
function ClearType({
  label,
  clear,
  onCleared,
}: {
  label: string;
  clear: () => Promise<void>;
  onCleared: () => void;
}) {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={`ft-clear${armed ? " armed" : ""}`}
      disabled={busy}
      onBlur={() => setArmed(false)}
      onClick={() => {
        if (!armed) {
          setArmed(true);
          return;
        }
        setBusy(true);
        clear()
          .then(onCleared)
          .catch(() => undefined)
          .finally(() => {
            setBusy(false);
            setArmed(false);
          });
      }}
    >
      {armed ? "Tap again — clears every day from the box" : label}
    </button>
  );
}

/** The cursor day's weight: its own weigh-in when there is one, else the running average. */
function weightOn(trends: FoodTrends, date: string): string {
  const own = trends.weights.filter((w) => localDate(new Date(w.measured_at)) === date).at(-1);
  if (own) return `Weight ${weightText(own.value)} ${trends.unit}`;
  const avg = trends.weight_avg7.find((p) => p.date === date);
  return avg ? `Weight ${weightText(avg.value)} ${trends.unit} · 7-day avg` : "No weigh-in";
}
