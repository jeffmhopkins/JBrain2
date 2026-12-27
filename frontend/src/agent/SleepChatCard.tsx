// Jerv's sleep cards (docs/plans/FOOD_TRACKER_PLAN.md, "Sleep cards in chat"; mock
// docs/mocks/food-tracker/sleep-chat-cards): one compact card per question, picked by Jerv
// through read_sleep's `card`, and none unless it asks. Drawn in the Today tab's stage colours
// with Trends' Glow, and every duration in h m. Read only: the numbers are the box's, already
// summed, so the card never adds stages up itself.

import { type ReactNode, useId } from "react";
import { clockTime, localDate, minutesText } from "../food/format";

type Band = "awake" | "light" | "deep" | "rem";

export interface CardRun {
  start: number;
  end: number;
  band: Band;
}

export interface CardNight {
  night: string;
  start: number;
  end: number;
  asleep: number;
  awake: number;
  light: number;
  deep: number;
  rem: number;
  wakeUps: number | null;
  runs: CardRun[];
}

interface CardWeek {
  first: string;
  last: string;
  asleep: number;
  deep: number | null;
  rem: number | null;
  awake: number;
  wakeUps: number | null;
}

const BANDS = new Set<Band>(["awake", "light", "deep", "rem"]);
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const numOrNull = (v: unknown): number | null =>
  typeof v === "number" && Number.isFinite(v) ? v : null;
const time = (v: unknown): number => (typeof v === "string" ? Date.parse(v) : Number.NaN);

function parseNight(raw: unknown): CardNight | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const start = time(r.start_at);
  const end = time(r.end_at);
  if (typeof r.night !== "string" || !(end > start)) return null;
  const runs = (Array.isArray(r.runs) ? r.runs : []).flatMap((x): CardRun[] => {
    if (!x || typeof x !== "object") return [];
    const o = x as Record<string, unknown>;
    const a = time(o.start);
    const b = time(o.end);
    const band = o.band as Band;
    return b > a && BANDS.has(band) ? [{ start: a, end: b, band }] : [];
  });
  return {
    night: r.night,
    start,
    end,
    asleep: num(r.asleep_min),
    awake: num(r.awake_min),
    light: num(r.light_min),
    deep: num(r.deep_min),
    rem: num(r.rem_min),
    wakeUps: numOrNull(r.wake_ups),
    runs,
  };
}

function parseWeek(raw: unknown): CardWeek | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.first !== "string" || typeof r.last !== "string") return null;
  return {
    first: r.first,
    last: r.last,
    asleep: num(r.asleep_min),
    deep: numOrNull(r.deep_min),
    rem: numOrNull(r.rem_min),
    awake: num(r.awake_min),
    wakeUps: numOrNull(r.wake_ups),
  };
}

const WEEKDAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTH = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Sat Dec 26 → Sun 27": the evening and the morning of a night dated the day it woke.
 *  Built by hand: toLocaleDateString orders weekday and day differently per engine. */
function nightSpan(n: CardNight): string {
  const a = new Date(n.start);
  const b = new Date(n.end);
  const day = (d: Date, month: boolean) =>
    `${WEEKDAY[d.getDay()]} ${month ? `${MONTH[d.getMonth()]} ` : ""}${d.getDate()}`;
  if (a.toDateString() === b.toDateString()) return day(b, true);
  return `${day(a, true)} → ${day(b, a.getMonth() !== b.getMonth())}`;
}

function nightLabel(n: CardNight): string {
  return n.night === localDate() ? "Last night" : "That night";
}

function shortDate(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

/** Wake-ups: awake runs between the first and last sleep, as the box counts them. */
export function wakeUpRuns(runs: CardRun[]): CardRun[] {
  const asleep = runs.flatMap((r, i) => (r.band === "awake" ? [] : [i]));
  const lo = asleep[0];
  const hi = asleep.at(-1);
  if (lo === undefined || hi === undefined) return [];
  return runs.slice(lo, hi + 1).filter((r) => r.band === "awake");
}

// Wake-ups this close read as one restless stretch: nine lines of "4:15, 4:22, 4:30" would
// bury the answer to "when was I waking up?".
const GROUP_GAP_MS = 20 * 60_000;

export interface WakeGroup {
  start: number;
  end: number;
  count: number;
  minutes: number;
}

export function groupWakeUps(wakes: CardRun[]): WakeGroup[] {
  const groups: WakeGroup[] = [];
  for (const w of wakes) {
    const mins = Math.round((w.end - w.start) / 60_000);
    const last = groups.at(-1);
    if (last && w.start - last.end <= GROUP_GAP_MS) {
      last.end = w.end;
      last.count += 1;
      last.minutes += mins;
    } else {
      groups.push({ start: w.start, end: w.end, count: 1, minutes: mins });
    }
  }
  return groups;
}

function Glow({ id, sd }: { id: string; sd: number }): ReactNode {
  return (
    <filter id={id} x="-20%" y="-60%" width="140%" height="220%">
      <feGaussianBlur stdDeviation={sd} result="b" />
      <feMerge>
        <feMergeNode in="b" />
        <feMergeNode in="SourceGraphic" />
      </feMerge>
    </filter>
  );
}

const W = 320;

function hourTicks(start: number, end: number, every: number): number[] {
  const out: number[] = [];
  const d = new Date(start);
  d.setMinutes(0, 0, 0);
  d.setHours(d.getHours() + 1);
  for (let t = d.getTime(); t < end; t += 3_600_000) {
    if (new Date(t).getHours() % every === 0) out.push(t);
  }
  return out;
}

function hourLabel(t: number): string {
  return new Date(t).toLocaleTimeString("en-US", { hour: "numeric" });
}

function StageKey({ n }: { n: CardNight }): ReactNode {
  if (!(n.deep || n.light || n.rem)) return null;
  return (
    <div className="slc-key">
      <span>
        <i className="slc-deep" />
        Deep {minutesText(n.deep)}
      </span>
      <span>
        <i className="slc-light" />
        Light {minutesText(n.light)}
      </span>
      <span>
        <i className="slc-rem" />
        REM {minutesText(n.rem)}
      </span>
      {n.awake > 0 && (
        <span>
          <i className="slc-awake" />
          Awake {minutesText(n.awake)}
        </span>
      )}
    </div>
  );
}

function NightCard({
  n,
  others,
}: {
  n: CardNight;
  others: { count: number; asleep: number } | null;
}) {
  const id = useId();
  const span = n.end - n.start;
  const x = (t: number) => ((t - n.start) / span) * W;
  const ticks = hourTicks(n.start, n.end, 3).filter((t) => x(t) > 56 && x(t) < W - 56);
  const gap = others ? n.asleep - others.asleep : 0;
  return (
    <>
      <div className="slc-lab">
        <span>{nightLabel(n)}</span>
        <span>{nightSpan(n)}</span>
      </div>
      <div className="slc-big">
        {minutesText(n.asleep)}
        <small>
          asleep · {clockTime(new Date(n.start).toISOString())} →{" "}
          {clockTime(new Date(n.end).toISOString())}
        </small>
      </div>
      {n.runs.length > 0 && (
        <svg viewBox={`0 0 ${W} 36`} className="slc-svg" role="img" aria-label="Stages">
          <defs>
            <Glow id={id} sd={2} />
          </defs>
          <g filter={`url(#${id})`}>
            {n.runs.map((r) => (
              <rect
                key={r.start}
                x={x(r.start) + 0.3}
                y={8}
                width={Math.max(0.8, x(r.end) - x(r.start) - 0.6)}
                height={15}
                rx={2.5}
                className={`slc-${r.band}`}
              />
            ))}
          </g>
          <text x={0} y={35} className="slc-axis">
            {clockTime(new Date(n.start).toISOString())}
          </text>
          {ticks.map((t) => (
            <text key={t} x={x(t)} y={35} className="slc-axis" textAnchor="middle">
              {hourLabel(t)}
            </text>
          ))}
          <text x={W} y={35} className="slc-axis" textAnchor="end">
            {clockTime(new Date(n.end).toISOString())}
          </text>
        </svg>
      )}
      <StageKey n={n} />
      {(n.wakeUps !== null || others) && (
        <div className="slc-note">
          {n.wakeUps !== null && `Woke ${n.wakeUps} ${n.wakeUps === 1 ? "time" : "times"}`}
          {n.wakeUps !== null && others && " · "}
          {others && (
            <>
              {gap === 0 ? (
                "the same as"
              ) : (
                <span className={gap > 0 ? "slc-more" : "slc-less"}>
                  {minutesText(Math.abs(gap))} {gap > 0 ? "more" : "less"}
                </span>
              )}
              {gap === 0 ? " " : " than "}
              the {minutesText(others.asleep)} average of the other{" "}
              {others.count === 1 ? "night" : `${others.count} nights`}
            </>
          )}
        </div>
      )}
    </>
  );
}

function WakeUpsCard({ n }: { n: CardNight }) {
  const id = useId();
  const span = n.end - n.start;
  const x = (t: number) => ((t - n.start) / span) * W;
  const wakes = wakeUpRuns(n.runs);
  const groups = groupWakeUps(wakes);
  const biggest = [...groups].sort((a, b) => b.count - a.count || b.minutes - a.minutes)[0];
  const ticks = hourTicks(n.start, n.end, 2);
  const at = (t: number) => clockTime(new Date(t).toISOString());
  return (
    <>
      <div className="slc-lab">
        <span>Wake-ups · {nightLabel(n).toLowerCase()}</span>
        <span>{minutesText(n.awake)} awake</span>
      </div>
      <div className="slc-big">
        {wakes.length === 0 ? "None" : `${wakes.length} ${wakes.length === 1 ? "time" : "times"}`}
        <small>
          {wakes.length === 0
            ? "slept straight through"
            : biggest && biggest.count > 1 && groups.length > 1
              ? `${biggest.count} of them ${at(biggest.start)} – ${at(biggest.end)}`
              : nightSpan(n)}
        </small>
      </div>
      <svg
        viewBox={`0 0 ${W} 48`}
        className="slc-svg"
        role="img"
        aria-label="Wake-ups in the night"
      >
        <defs>
          <Glow id={id} sd={2.4} />
        </defs>
        <rect x={0} y={8} width={W} height={16} rx={8} className="slc-track" />
        {n.runs
          .filter((r) => r.band !== "awake")
          .map((r) => (
            <rect
              key={r.start}
              x={x(r.start)}
              y={14}
              width={Math.max(0.5, x(r.end) - x(r.start))}
              height={4}
              className="slc-dim"
            />
          ))}
        <g filter={`url(#${id})`}>
          {wakes.map((r) => (
            <rect
              key={r.start}
              x={x(r.start)}
              y={8}
              width={Math.max(3, x(r.end) - x(r.start))}
              height={16}
              rx={3}
              className="slc-awake"
            />
          ))}
        </g>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={28} y2={31} className="slc-tick" />
            <text x={x(t)} y={43} className="slc-axis" textAnchor="middle">
              {hourLabel(t)}
            </text>
          </g>
        ))}
      </svg>
      {groups.length > 0 && (
        <ul className="slc-list">
          {groups.map((g) => (
            <li key={g.start}>
              <span>
                {at(g.start)} – {at(g.end)}
                {g.count > 1 && ` · ${g.count} wake-ups`}
              </span>
              <b>{minutesText(g.minutes)}</b>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** Minutes on one evening-to-morning clock: anything before 3 PM is the next morning. */
function clockMin(t: number): number {
  const d = new Date(t);
  const m = d.getHours() * 60 + d.getMinutes();
  return m < 15 * 60 ? m + 1440 : m;
}

function weekday(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  return `${WEEKDAY[d.getDay()]} ${d.getDate()}`;
}

function avgText(nights: CardNight[]): string {
  return minutesText(nights.reduce((s, n) => s + n.asleep, 0) / nights.length);
}

function rangeText(nights: CardNight[]): string {
  const first = nights[0];
  const last = nights.at(-1);
  return first && last ? `${shortDate(first.night)} – ${shortDate(last.night)}` : "";
}

const ROW = 21;

function ScheduleCard({ nights }: { nights: CardNight[] }) {
  const id = useId();
  const L = 46;
  const R = 46;
  const lo = Math.floor(Math.min(...nights.map((n) => clockMin(n.start))) / 60) * 60;
  // A sleep ending past 3 PM still ends after it began: carried a day on, not folded back.
  const endOf = (n: CardNight) =>
    clockMin(n.end) + (clockMin(n.end) < clockMin(n.start) ? 1440 : 0);
  const hi = Math.ceil(Math.max(...nights.map(endOf)) / 60) * 60;
  const x = (m: number) => L + ((m - lo) / Math.max(60, hi - lo)) * (W - L - R);
  const H = nights.length * ROW;
  const step = hi - lo > 8 * 60 ? 180 : 120;
  const ticks: number[] = [];
  for (let m = Math.ceil(lo / step) * step; m <= hi; m += step) ticks.push(m);
  const tickLabel = (m: number) => {
    const h = Math.floor(m / 60) % 24;
    return `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`;
  };
  return (
    <>
      <div className="slc-lab">
        <span>{nights.length} nights</span>
        <span>{rangeText(nights)}</span>
      </div>
      <div className="slc-big">
        {avgText(nights)}
        <small>average asleep</small>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H + 16}`}
        className="slc-svg"
        role="img"
        aria-label="Each night, bed to wake"
      >
        <defs>
          <Glow id={id} sd={1.4} />
        </defs>
        {ticks.map((m) => (
          <g key={m}>
            <line x1={x(m)} x2={x(m)} y1={0} y2={H} className="slc-grid" />
            <text x={x(m)} y={H + 13} className="slc-axis" textAnchor="middle">
              {tickLabel(m)}
            </text>
          </g>
        ))}
        {nights.map((n, i) => {
          const y = i * ROW + 3;
          const a = x(clockMin(n.start));
          const b = x(endOf(n));
          const span = n.end - n.start;
          const newest = i === nights.length - 1;
          return (
            <g key={n.night}>
              <text x={0} y={y + 10} className={newest ? "slc-axis slc-now" : "slc-axis"}>
                {weekday(n.night)}
              </text>
              <g filter={`url(#${id})`}>
                {n.runs.length > 0 ? (
                  n.runs.map((r) => (
                    <rect
                      key={r.start}
                      x={a + ((r.start - n.start) / span) * (b - a)}
                      y={y}
                      width={Math.max(0.6, ((r.end - r.start) / span) * (b - a) - 0.3)}
                      height={13}
                      rx={2}
                      className={`slc-${r.band}`}
                    />
                  ))
                ) : (
                  <rect
                    x={a}
                    y={y}
                    width={Math.max(1, b - a)}
                    height={13}
                    rx={3}
                    className="slc-light"
                  />
                )}
              </g>
              <text
                x={W}
                y={y + 10}
                className={newest ? "slc-axis slc-now" : "slc-axis"}
                textAnchor="end"
              >
                {minutesText(n.asleep)}
              </text>
            </g>
          );
        })}
      </svg>
    </>
  );
}

function TrendCard({ nights }: { nights: CardNight[] }) {
  const id = useId();
  const top = 16;
  const H = 70;
  const values = nights.map((n) => n.asleep);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const lo = Math.max(0, min - 30);
  const hi = max + 30;
  const pad = 12;
  const x = (i: number) => pad + (i * (W - 2 * pad)) / Math.max(1, nights.length - 1);
  const y = (m: number) => top + (1 - (m - lo) / (hi - lo)) * H;
  const avg = values.reduce((s, v) => s + v, 0) / values.length;
  let d = `M${x(0)},${y(values[0] ?? 0)}`;
  for (let i = 1; i < values.length; i++) {
    const cx = (x(i - 1) + x(i)) / 2;
    d += ` C${cx},${y(values[i - 1] ?? 0)} ${cx},${y(values[i] ?? 0)} ${x(i)},${y(values[i] ?? 0)}`;
  }
  const few = nights.length <= 10;
  const iMin = values.indexOf(min);
  const iMax = values.indexOf(max);
  const labelled = (i: number) => few || i === iMin || i === iMax || i === values.length - 1;
  const every = Math.ceil(nights.length / 7);
  // A night lower than both neighbours takes its label under the dot, off the line.
  const dip = (i: number) =>
    (values[i - 1] ?? Number.POSITIVE_INFINITY) > (values[i] ?? 0) &&
    (values[i + 1] ?? Number.POSITIVE_INFINITY) > (values[i] ?? 0);
  return (
    <>
      <div className="slc-lab">
        <span>Sleep · {nights.length} nights</span>
        <span>
          {minutesText(min)} – {minutesText(max)}
        </span>
      </div>
      <div className="slc-big">
        {avgText(nights)}
        <small>nightly avg</small>
      </div>
      <svg
        viewBox={`0 0 ${W} ${top + H + 16}`}
        className="slc-svg"
        role="img"
        aria-label="Time asleep each night"
      >
        <defs>
          <Glow id={id} sd={2.6} />
          <linearGradient id={`${id}f`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" className="slc-fill-top" />
            <stop offset="1" className="slc-fill-bottom" />
          </linearGradient>
        </defs>
        <line x1={0} x2={W} y1={y(avg)} y2={y(avg)} className="slc-avg" />
        <path
          d={`${d} L${x(values.length - 1)},${top + H} L${x(0)},${top + H} Z`}
          fill={`url(#${id}f)`}
        />
        <path d={d} className="slc-line" filter={`url(#${id})`} />
        {nights.map((n, i) => (
          <g key={n.night}>
            {(few || labelled(i)) && (
              <circle
                cx={x(i)}
                cy={y(n.asleep)}
                r={i === nights.length - 1 ? 3.6 : 2.4}
                className={i === nights.length - 1 ? "slc-dot slc-dot-now" : "slc-dot"}
              />
            )}
            {labelled(i) && (
              <text
                x={x(i)}
                y={dip(i) ? y(n.asleep) + 13 : y(n.asleep) - 7}
                className="slc-axis slc-val"
                textAnchor="middle"
              >
                {minutesText(n.asleep).replace(" ", "")}
              </text>
            )}
            {i % every === 0 || i === nights.length - 1 ? (
              <text x={x(i)} y={top + H + 13} className="slc-axis" textAnchor="middle">
                {few ? new Date(`${n.night}T12:00:00`).getDate() : shortDate(n.night)}
              </text>
            ) : null}
          </g>
        ))}
      </svg>
    </>
  );
}

function CompareCard({ now, before }: { now: CardWeek; before: CardWeek }) {
  const gap = now.asleep - before.asleep;
  const rows: {
    label: string;
    a: number | null;
    b: number | null;
    max: number;
    cls: string;
    text: string;
  }[] = [
    {
      label: "Asleep",
      a: now.asleep,
      b: before.asleep,
      max: 600,
      cls: "slc-deep",
      text: minutesText(now.asleep),
    },
    {
      label: "Deep",
      a: now.deep,
      b: before.deep,
      max: 150,
      cls: "slc-deep",
      text: now.deep === null ? "–" : minutesText(now.deep),
    },
    {
      label: "REM",
      a: now.rem,
      b: before.rem,
      max: 150,
      cls: "slc-rem",
      text: now.rem === null ? "–" : minutesText(now.rem),
    },
    {
      label: "Awake",
      a: now.awake,
      b: before.awake,
      max: 150,
      cls: "slc-awake",
      text: minutesText(now.awake),
    },
    {
      label: "Wake-ups",
      a: now.wakeUps,
      b: before.wakeUps,
      max: 12,
      cls: "slc-awake",
      text: now.wakeUps === null ? "–" : `${now.wakeUps} a night`,
    },
  ];
  // Each row's scale fits both weeks, so a long-sleep owner's bars don't all pin full.
  const scale = (r: (typeof rows)[number]) => Math.max(r.max, (r.a ?? 0) * 1.15, (r.b ?? 0) * 1.15);
  return (
    <>
      <div className="slc-lab">
        <span>This week against last</span>
        <span>
          {shortDate(now.first)}–{shortDate(now.last)} · {shortDate(before.first)}–
          {shortDate(before.last)}
        </span>
      </div>
      <div className="slc-big">
        {gap === 0 ? "Same" : `${gap > 0 ? "+" : "−"}${minutesText(Math.abs(gap))}`}
        <small>
          {gap === 0 ? "time asleep a night" : `${gap > 0 ? "more" : "less"} asleep a night`}
        </small>
      </div>
      <div className="slc-cmp">
        {rows
          .filter((r) => r.a !== null)
          .map((r) => (
            <div className="slc-cmp-row" key={r.label}>
              <span className="slc-cmp-n">{r.label}</span>
              <span className="slc-cmp-t">
                <b className={r.cls} style={{ width: `${((r.a ?? 0) / scale(r)) * 100}%` }} />
                {r.b !== null && <em style={{ left: `${(r.b / scale(r)) * 100}%` }} />}
              </span>
              <span className="slc-cmp-v">{r.text}</span>
            </div>
          ))}
      </div>
      <div className="slc-key">
        <span>
          <i className="slc-tickmark" />
          Last week
        </span>
      </div>
    </>
  );
}

export function SleepChatCard({
  data,
}: {
  data: Record<string, unknown>;
}): ReactNode {
  const kind = typeof data.kind === "string" ? data.kind : "";
  const nights = (Array.isArray(data.nights) ? data.nights : [])
    .map(parseNight)
    .filter((n): n is CardNight => n !== null);
  const newest = nights.at(-1);
  let body: ReactNode = null;
  if ((kind === "night" || kind === "wakeups") && newest) {
    const o = data.others as Record<string, unknown> | undefined;
    const others =
      o && typeof o === "object" && num(o.count) > 0
        ? { count: num(o.count), asleep: num(o.asleep_min) }
        : null;
    body = kind === "night" ? <NightCard n={newest} others={others} /> : <WakeUpsCard n={newest} />;
  } else if (kind === "nights" && nights.length > 1) {
    body = <ScheduleCard nights={nights} />;
  } else if (kind === "trend" && nights.length > 1) {
    body = <TrendCard nights={nights} />;
  } else if (kind === "compare") {
    const w = data.weeks as Record<string, unknown> | undefined;
    const now = parseWeek(w?.this);
    const before = parseWeek(w?.prior);
    if (now && before) body = <CompareCard now={now} before={before} />;
  }
  if (!body) return <div className="tv-cc-empty">No sleep to show.</div>;
  return (
    <section className="food-card slc" aria-label="Sleep">
      {body}
    </section>
  );
}
