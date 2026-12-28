// Trends (option A of mocks/food-tracker/trends-graphs, the owner's pick 2026-12-27): a year read
// once, looked at through one window that every chart shares, so a pinch or a pan on any of them
// moves all of them. Each row is a band chart: the average glowing inside its low-to-high band,
// bucketed by day, week or month as the window widens. The span chips ease the window to the last
// week, month, quarter, half or year. Pinched in past three days the axis reads hours: heart rate
// draws the phone's minute averages and weight each weigh-in where it fell (owner, 2026-12-28:
// "make sure the trends page ends up having full resolution"); calories and sleep are one number
// a day on the box, so a day stays their finest. A night held on the sleep chart opens that
// night's stages.
// The Food screen's Trends tab; Back (the gesture) returns to Today.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { BandChart, type FinePt, between, fineX } from "./BandChart";
import { HeartDaySheet, dayBounds } from "./HeartDaySheet";
import { SleepNight } from "./SleepNight";
import { summarize } from "./bands";
import { useChartWindow } from "./chartWindow";
import { kcalText, localDate, minutesText, tzOffsetMinutes, weightText } from "./format";
import type { BurnedSync } from "./healthConnect";
import {
  SPANS,
  TREND_DAYS,
  dayValues,
  edgeWeeks,
  inWindow,
  shortDate,
  weighInsByDay,
} from "./trends";
import type { FoodTrends, HeartSample, TrendDay } from "./types";

export function TrendsView({
  onBack,
  health,
  refresh = 0,
}: {
  onBack: () => void;
  /** Bumped by each Health Connect sync the box took: the year is read again. */
  refresh?: number | undefined;
  /** The phone's Health Connect sync, so a prompt put away on Today can still be taken up here. */
  health?: BurnedSync | undefined;
}) {
  useBackLayer(onBack);
  const [trends, setTrends] = useState<FoodTrends | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  // Turning Health Connect on brings days the last read didn't have.
  const healthOn = health?.state === "on";

  // biome-ignore lint/correctness/useExhaustiveDependencies: `reloads`, `refresh` and `healthOn` ask for the year again.
  useEffect(() => {
    let gone = false;
    setError(null);
    api
      .foodTrends(TREND_DAYS, tzOffsetMinutes())
      .then((t) => {
        if (!gone) setTrends(t);
      })
      .catch((e: unknown) => {
        if (!gone) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      gone = true;
    };
  }, [reloads, refresh, healthOn]);

  if (error) {
    return (
      <div className="food-card food-pad food-error" role="alert">
        <p>Couldn't load trends — {error}</p>
        <button type="button" className="food-btn" onClick={() => setReloads((n) => n + 1)}>
          Try again
        </button>
      </div>
    );
  }
  return trends ? (
    <Body trends={trends} onCleared={() => setReloads((n) => n + 1)} health={health} />
  ) : null;
}

const DEFAULT_SPAN = SPANS[2];
/** The narrowest window, in days: six hours, where a minute of heart rate is a few pixels. */
const MIN_SPAN = 0.25;
/** At this many days or fewer the rows draw their readings by the hour. */
const FINE_DAYS = 3;

function Body({
  trends,
  onCleared,
  health,
}: {
  trends: FoodTrends;
  onCleared: () => void;
  health: BurnedSync | undefined;
}) {
  const days = trends.days;
  // The span's last day is the box's today, still being eaten and burned. Read from the data, not
  // the clock, so a tab left open past midnight doesn't start counting a half day.
  const today = days.at(-1)?.date ?? localDate();
  const n = days.length;
  const ctl = useChartWindow(n, { a: n - DEFAULT_SPAN.days, b: n }, MIN_SPAN);
  const [cursor, setCursor] = useState<number | null>(null);
  const [night, setNight] = useState<string | null>(null);
  const [heartDay, setHeartDay] = useState<string | null>(null);
  // Each day's minute heart rate, read once the window is narrow enough to draw it.
  const [minutes, setMinutes] = useState<ReadonlyMap<string, HeartSample[]>>(new Map());
  const asked = useRef(new Set<string>());
  // Bumped when the year is read again, so a read that started before it is dropped.
  const generation = useRef(0);
  const dateOf = useCallback(
    (i: number) => new Date(`${days[Math.max(0, Math.min(n - 1, i))]?.date ?? today}T12:00`),
    [days, n, today],
  );
  const series = useMemo(() => {
    const weighIns = weighInsByDay(trends.weights);
    return {
      weight: days.map((d) => weighIns.get(d.date) ?? null),
      // Today is still being eaten and burned, so it would drag every average down.
      eaten: dayValues(days, (d) => (d.date === today ? null : d.kcal)),
      burned: dayValues(days, (d) => (d.date === today ? null : d.burned_kcal)),
      sleep: dayValues(days, (d) => (d.asleep_min == null ? null : d.asleep_min / 60)),
      heart: dayValues(days, (d) => d.resting_bpm ?? null),
    };
  }, [days, trends.weights, today]);
  const fineOn = ctl.w.b - ctl.w.a <= FINE_DAYS;
  // The days in view, a day either side so a pan finds its line already there.
  const fineFrom = Math.max(0, Math.floor(ctl.w.a) - 1);
  const fineTo = Math.min(n, Math.ceil(ctl.w.b) + 1);
  const wantDays = fineOn
    ? days
        .slice(fineFrom, fineTo)
        .filter((d) => !minutes.has(d.date) && !asked.current.has(d.date))
        .map((d) => d.date)
    : [];
  const wantKey = wantDays.join(",");
  useEffect(() => {
    if (!wantKey) return;
    for (const date of wantKey.split(",")) {
      if (asked.current.has(date)) continue;
      // Asked once: a window that shifts while the read is out doesn't ask again.
      asked.current.add(date);
      const { t0, t1 } = dayBounds(date);
      const gen = generation.current;
      api
        .foodHeartDay(date, tzOffsetMinutes(t0), tzOffsetMinutes(t1))
        .then((d) => {
          if (gen === generation.current) setMinutes((m) => new Map(m).set(date, d.samples));
        })
        // A day that won't load is drawn without its minutes, and asked for again next pinch.
        .catch(() => {
          if (gen === generation.current) asked.current.delete(date);
        });
    }
  }, [wantKey]);
  // A sync or a reload read the year again: today's minutes have grown, so read them again too.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `trends` changing is the signal.
  useEffect(() => {
    generation.current += 1;
    asked.current.clear();
    setMinutes(new Map());
  }, [trends]);
  // Leaving the hours, a held moment becomes its day again: the rows read days there.
  useEffect(() => {
    if (!fineOn && cursor !== null && !Number.isInteger(cursor)) setCursor(Math.floor(cursor));
  }, [fineOn, cursor]);
  const index = useMemo(() => new Map(days.map((d, i) => [d.date, i])), [days]);
  const fine = useMemo(() => {
    const at = (iso: string): number | null => {
      const t = new Date(iso);
      const i = index.get(localDate(t));
      return i === undefined ? null : fineX(i, t.getTime(), dateOf);
    };
    const heart: FinePt[] = [];
    for (const d of days) {
      for (const s of minutes.get(d.date) ?? []) {
        const x = at(s.at);
        if (x !== null) heart.push({ x, v: s.bpm });
      }
    }
    heart.sort((p, q) => p.x - q.x);
    const weight = trends.weights
      .map((e) => ({ x: at(e.measured_at), v: e.value }))
      .filter((q): q is FinePt => q.x !== null)
      .sort((p, q) => p.x - q.x);
    return { heart, weight };
  }, [days, minutes, trends.weights, index, dateOf]);
  const view = (v: ReadonlyArray<number | null>) => summarize(inWindow(v, ctl.w));
  const any = (v: ReadonlyArray<number | null>) => v.some((x) => x != null);
  const span = ctl.w.b - ctl.w.a;
  const atEnd = ctl.w.b >= n - 0.5;
  const shown = inWindow(days, ctl.w);
  // Fine, the cursor is a moment, not a day: the day it falls in.
  const picked: TrendDay | undefined = cursor === null ? undefined : days[Math.floor(cursor)];

  const ends = edgeWeeks(series.weight, ctl.w);
  const lastWeek = ends?.last ?? null;
  // Under a week apart, the first and last weeks overlap and the move is noise.
  const change = ends && ends.days >= 7 ? ends.last.avg - ends.first.avg : null;
  const eaten = view(series.eaten);
  const burned = view(series.burned);
  const sleep = view(series.sleep);
  // Fine, the heart row's figures are the minutes in view, as its line is.
  const heartFine = fineOn
    ? summarize(between(fine.heart, ctl.w.a, ctl.w.b).map((q) => q.v))
    : null;
  const heart = heartFine ?? view(series.heart);
  const protein = summarize(shown.filter((d) => d.date !== today).map((d) => d.protein_g));
  const logged = shown.filter((d) => d.meals > 0).length;

  return (
    <>
      <fieldset className="seg-row ft-spans" aria-label="Span">
        {SPANS.map((s) => {
          const on = atEnd && Math.abs(span - s.days) < 0.5;
          return (
            <button
              key={s.label}
              type="button"
              aria-pressed={on}
              className={`seg${on ? " seg-on" : ""}`}
              onClick={() => {
                setCursor(null);
                ctl.animateTo({ a: n - s.days, b: n });
              }}
            >
              {s.label}
            </button>
          );
        })}
      </fieldset>
      <p className="ft-readout-hint">
        {fineOn
          ? "Pinch to zoom · drag to pan · hold to read a minute"
          : "Pinch to zoom · drag to pan · hold to read a day"}
      </p>

      <section className="food-card food-pad ft-card" aria-label="Weight">
        <div className="ft-head">
          <div className="food-grow">
            <span className="food-lab">Weight</span>
            {lastWeek ? (
              <span className="food-mid">
                {weightText(lastWeek.avg)}
                <small>{trends.unit} · 7-day avg</small>
              </span>
            ) : (
              <span className="food-weight-none">No weigh-ins in view</span>
            )}
          </div>
          {change !== null && (
            <div className={`ft-change ${change < 0 ? "ft-down" : change > 0 ? "ft-up" : ""}`}>
              <span>
                {change > 0 ? "▲ " : change < 0 ? "▼ " : ""}
                {weightText(Math.abs(change))} {trends.unit}
              </span>
              <span className="ft-since">in view</span>
            </div>
          )}
        </div>
        {any(series.weight) && (
          <>
            <BandChart
              label="Weight"
              tone="steel"
              values={series.weight}
              dateOf={dateOf}
              ctl={ctl}
              cursor={cursor}
              onCursor={setCursor}
              height={170}
              fmt={(v) => `${weightText(v)} ${trends.unit}`}
              live={false}
              fineBelow={FINE_DAYS}
              fine={{ pts: fine.weight, dots: true }}
            />
            <Legend tone="steel" what="Average" />
          </>
        )}
      </section>

      <section className="food-card food-pad ft-card" aria-label="Calories">
        <div className="ft-head">
          <div className="food-grow">
            <span className="food-lab">Calories</span>
            {eaten ? (
              <span className="food-mid">
                {kcalText(eaten.avg)}
                <small>kcal eaten · daily avg</small>
              </span>
            ) : (
              <span className="food-weight-none">No meals estimated in view</span>
            )}
            {burned && (
              <span className="ft-sub">
                {eaten && (
                  <b className={burned.avg > eaten.avg ? "ft-down" : "ft-up"}>
                    {burned.avg > eaten.avg ? "−" : "+"}
                    {kcalText(Math.abs(burned.avg - eaten.avg))}/day{" "}
                  </b>
                )}
                vs {kcalText(burned.avg)} burned
              </span>
            )}
          </div>
        </div>
        {(any(series.eaten) || any(series.burned)) && (
          <>
            <BandChart
              label="Calories eaten, with calories burned"
              tone="amber"
              values={series.eaten}
              burned={any(series.burned) ? series.burned : undefined}
              dateOf={dateOf}
              ctl={ctl}
              cursor={cursor}
              onCursor={setCursor}
              height={170}
              fmt={(v) => kcalText(v)}
              live={false}
              fineBelow={FINE_DAYS}
            />
            <div className="ft-legend">
              <span>
                <i className="ft-key fb-key-amber" />
                Eaten
              </span>
              {any(series.burned) && (
                <>
                  <span>
                    <i className="ft-key ft-key-burned" />
                    Burned · Health Connect
                  </span>
                  <span>
                    <i className="ft-key fb-key-deficit" />
                    Deficit
                  </span>
                </>
              )}
            </div>
          </>
        )}
      </section>

      {any(series.sleep) && (
        <section className="food-card food-pad ft-card" aria-label="Sleep">
          <div className="ft-head">
            <div className="food-grow">
              <span className="food-lab">Sleep</span>
              {sleep ? (
                <span className="food-mid">
                  {minutesText(sleep.avg * 60)}
                  <small>asleep · nightly avg</small>
                </span>
              ) : (
                <span className="food-weight-none">No nights in view</span>
              )}
            </div>
            {sleep && (
              <div className="ft-change">
                <span>
                  {minutesText(sleep.min * 60)} – {minutesText(sleep.max * 60)}
                </span>
                <span className="ft-since">shortest – longest</span>
              </div>
            )}
          </div>
          <BandChart
            label="Hours asleep"
            tone="violet"
            values={series.sleep}
            dateOf={dateOf}
            ctl={ctl}
            cursor={cursor}
            onCursor={setCursor}
            height={150}
            fmt={(v) => minutesText(v * 60)}
            yfmt={(v) => `${v}h`}
            fineBelow={FINE_DAYS}
          />
          {picked?.asleep_min != null && (
            <button type="button" className="ft-night" onClick={() => setNight(picked.date)}>
              See the night of {shortDate(picked.date)} ›
            </button>
          )}
        </section>
      )}

      {any(series.heart) && (
        <section className="food-card food-pad ft-card" aria-label="Heart rate">
          <div className="ft-head">
            <div className="food-grow">
              <span className="food-lab">
                {heartFine ? "Heart rate · by the minute" : "Heart rate · resting"}
              </span>
              {heart ? (
                <span className="food-mid">
                  {Math.round(heart.avg)}
                  <small>bpm · avg</small>
                </span>
              ) : (
                <span className="food-weight-none">No heart rate in view</span>
              )}
            </div>
            {heart && (
              <div className="ft-change">
                <span>
                  {Math.round(heart.min)} – {Math.round(heart.max)} bpm
                </span>
                <span className="ft-since">lowest – highest</span>
              </div>
            )}
          </div>
          <BandChart
            label={heartFine ? "Heart rate by the minute" : "Resting heart rate"}
            tone="rose"
            values={series.heart}
            dateOf={dateOf}
            ctl={ctl}
            cursor={cursor}
            onCursor={setCursor}
            height={130}
            fmt={(v) => `${Math.round(v)} bpm`}
            fineBelow={FINE_DAYS}
            fine={{ pts: fine.heart }}
          />
          {picked?.resting_bpm != null && (
            <button type="button" className="ft-heart" onClick={() => setHeartDay(picked.date)}>
              See the heart rate of {shortDate(picked.date)} ›
            </button>
          )}
        </section>
      )}

      <div className="ft-stats">
        <div className="ft-stat">
          <b>{protein === null ? "–" : `${Math.round(protein.avg)} g`}</b>
          <span>protein / day</span>
        </div>
        <div className="ft-stat">
          <b>
            {logged} of {shown.length}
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
      {any(series.burned) && (
        <ClearType
          label="Clear calories burned"
          clear={() => api.foodClearBurned()}
          onCleared={onCleared}
        />
      )}
      {any(series.sleep) && (
        <ClearType label="Clear sleep" clear={() => api.foodClearSleep()} onCleared={onCleared} />
      )}
      {night && <SleepNight date={night} recent={days} onClose={() => setNight(null)} />}
      {heartDay && <HeartDaySheet date={heartDay} onClose={() => setHeartDay(null)} />}
    </>
  );
}

function Legend({ tone, what }: { tone: string; what: string }) {
  return (
    <div className="ft-legend">
      <span>
        <i className={`ft-key fb-key-${tone}`} />
        {what}
      </span>
      <span>
        <i className={`ft-key fb-key-band fb-key-${tone}`} />
        Low–high range
      </span>
      <span>
        <i className={`ft-key fb-key-mid fb-key-${tone}`} />
        Middle half
      </span>
    </div>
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
