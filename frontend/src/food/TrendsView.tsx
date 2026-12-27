// Trends (mock docs/mocks/food-tracker/trends.html): the weight's 7-day average over weigh-in
// dots, calories as daily bars under each week's average, and two plain stats. Opened from the
// Food top bar; Back (the chevron or the gesture) returns to Today.

import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { CaloriesChart, WeightChart } from "./TrendCharts";
import { kcalText, localDate, tzOffsetMinutes, weightText } from "./format";
import {
  DAILY_BARS_MAX,
  SPANS,
  type Span,
  daysLogged,
  kcalAverage,
  proteinAverage,
  shortDate,
  weightChange,
} from "./trends";
import type { FoodTrends } from "./types";

export function TrendsView({ onBack }: { onBack: () => void }) {
  useBackLayer(onBack);
  const [span, setSpan] = useState<Span>(SPANS[2]);
  const [data, setData] = useState<{ days: number; trends: FoodTrends } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `reloads` asks for the same span again.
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
  }, [span, reloads]);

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
        <Body trends={t} span={span} today={today} />
      ) : null}
    </>
  );
}

function Body({ trends, span, today }: { trends: FoodTrends; span: Span; today: string }) {
  const dates = trends.days.map((d) => d.date);
  const last = trends.weight_avg7.at(-1);
  const change = weightChange(trends.weight_avg7);
  const kcal = kcalAverage(trends.days, today);
  const protein = proteinAverage(trends.days, today);
  const daily = trends.days.length <= DAILY_BARS_MAX;
  return (
    <>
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
            <WeightChart dates={dates} weights={trends.weights} avg={trends.weight_avg7} />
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
          </div>
        </div>
        {kcal !== null && (
          <>
            <CaloriesChart days={trends.days} today={today} />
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
            </div>
          </>
        )}
      </section>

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
    </>
  );
}
