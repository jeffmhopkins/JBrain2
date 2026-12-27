// One night, opened from Today's last-night card or a night held on Trends (mock
// mocks/food-tracker/trends-graphs "Sleep", owner's pick 2026-12-27): a lane per stage, awake on
// top and deep at the bottom, each stretch a block in its lane and a thin line joining it to the
// next, so the night reads as the climb in and out of deep sleep. Pinch into the night, hold to
// read a stretch. Under it the heart rate through the night on the same clock, then the night's
// numbers and each stage against the last 30 nights. Health Connect has no restlessness record,
// so there is no lane for it.

import { useEffect, useId, useMemo, useState } from "react";
import { api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { BAND } from "./SleepCard";
import { type Pt, smoothPath } from "./bands";
import { useChartWindow, useGestures, useWidth } from "./chartWindow";
import {
  clockTime,
  dayTitle,
  localDate,
  minutesText,
  shiftDate,
  tzOffsetFor,
  tzOffsetMinutes,
} from "./format";
import type { HeartSample, Night, TrendDay } from "./types";

type Lane = "awake" | "rem" | "light" | "deep";
/** The comparison's nights: the 30 before the one shown, read with room for gaps. */
const COMPARE_NIGHTS = 30;
const RECENT_READ = 60;
const LANES: Lane[] = ["awake", "rem", "light", "deep"];
const LANE_NAME: Record<Lane, string> = {
  awake: "Awake",
  rem: "REM",
  light: "Light",
  deep: "Deep",
};
const MINUTES: Record<Lane, keyof Night> = {
  awake: "awake_min",
  rem: "rem_min",
  light: "light_min",
  deep: "deep_min",
};

export interface Stretch {
  lane: Lane;
  /** Minutes from the first stage's start. */
  s: number;
  e: number;
}

/** The night's stages folded into four lanes, neighbours in one lane merged. */
export function stretches(night: Night): Stretch[] {
  const first = night.stages[0];
  if (!first) return [];
  const t0 = Date.parse(first.start);
  const out: Stretch[] = [];
  for (const st of night.stages) {
    const lane = BAND[st.stage];
    const s = (Date.parse(st.start) - t0) / 60000;
    const e = (Date.parse(st.end) - t0) / 60000;
    if (!(e > s)) continue;
    const prev = out.at(-1);
    if (prev && prev.lane === lane && s - prev.e < 0.5) prev.e = e;
    else out.push({ lane, s, e });
  }
  return out;
}

/** Wake-ups are awake stretches between two sleeping ones; falling asleep is the awake time
 *  before the first sleeping stretch. */
export function nightFacts(list: Stretch[]): { toSleep: number; wakes: number; inBed: number } {
  const firstAsleep = list.findIndex((x) => x.lane !== "awake");
  const lastAsleep = list.findLastIndex((x) => x.lane !== "awake");
  const toSleep = firstAsleep > 0 ? (list[firstAsleep]?.s ?? 0) : 0;
  const wakes = list.filter((x, i) => x.lane === "awake" && i > firstAsleep && i < lastAsleep);
  return { toSleep, wakes: wakes.length, inBed: list.at(-1)?.e ?? 0 };
}

export function SleepNight({
  date: initial,
  recent,
  onClose,
}: {
  /** The local date the night ended. */
  date: string;
  /** The last nights' minutes per stage, for the comparison; left out it isn't shown. */
  recent?: TrendDay[] | undefined;
  onClose: () => void;
}) {
  const today = localDate();
  const [date, setDate] = useState(initial);
  const [night, setNight] = useState<Night | null | undefined>(undefined);
  const [heart, setHeart] = useState<HeartSample[]>([]);
  // Opened from Today there is no year at hand: read the recent nights for the comparison.
  const [own, setOwn] = useState<TrendDay[] | undefined>(undefined);
  useEffect(() => {
    if (recent) return;
    let gone = false;
    api
      .foodTrends(RECENT_READ, tzOffsetMinutes())
      .then((t) => !gone && setOwn(t.days))
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [recent]);
  useEffect(() => {
    let gone = false;
    setNight(undefined);
    setHeart([]);
    api
      .foodDay(date, tzOffsetFor(date))
      .then((d) => {
        if (gone) return;
        setNight(d.sleep ?? null);
        setHeart(d.heart_samples ?? []);
      })
      .catch(() => !gone && setNight(null));
    return () => {
      gone = true;
    };
  }, [date]);
  const title = date === today ? "Last night" : `Sleep · ${dayTitle(date, today)}`;
  return (
    <Sheet title={title} onClose={onClose}>
      <div className="sn">
        <div className="sn-head">
          <button
            type="button"
            className="sn-nav"
            aria-label="Night before"
            onClick={() => setDate(shiftDate(date, -1))}
          >
            ‹
          </button>
          <div className="sn-title">
            {night ? (
              <>
                <span className="food-lab">
                  {clockTime(night.start_at)} – {clockTime(night.end_at)}
                </span>
                <span className="food-mid">
                  {minutesText(night.asleep_min)}
                  <small>asleep</small>
                </span>
              </>
            ) : (
              <span className="food-weight-none">
                {night === undefined ? "Loading…" : "No sleep on record for this night"}
              </span>
            )}
          </div>
          <button
            type="button"
            className="sn-nav"
            aria-label="Night after"
            disabled={date >= today}
            onClick={() => setDate(shiftDate(date, 1))}
          >
            ›
          </button>
        </div>
        {night && night.stages.length > 0 && (
          <NightBody key={night.night} night={night} heart={heart} recent={recent ?? own} />
        )}
      </div>
    </Sheet>
  );
}

function NightBody({
  night,
  heart,
  recent,
}: {
  night: Night;
  heart: HeartSample[];
  recent: TrendDay[] | undefined;
}) {
  const list = useMemo(() => stretches(night), [night]);
  const facts = nightFacts(list);
  const total = Math.max(1, facts.inBed);
  const ctl = useChartWindow(total, { a: 0, b: total }, Math.min(20, total));
  const [cursor, setCursor] = useState<number | null>(null);
  const t0 = Date.parse(night.stages[0]?.start ?? night.start_at);
  const eff = Math.round((night.asleep_min / total) * 100);
  return (
    <>
      <Lanes list={list} ctl={ctl} t0={t0} cursor={cursor} onCursor={setCursor} night={night} />
      <NightHeart heart={heart} t0={t0} ctl={ctl} cursor={cursor} />
      <p className="ft-readout-hint">
        Pinch to zoom into the night · hold to read a stage and its heart rate
      </p>
      <div className="sn-stats">
        <div className="ft-stat">
          <b>{minutesText(total)}</b>
          <span>in bed</span>
        </div>
        <div className="ft-stat">
          <b>{eff}%</b>
          <span>efficiency</span>
        </div>
        <div className="ft-stat">
          <b>{minutesText(facts.toSleep)}</b>
          <span>to fall asleep</span>
        </div>
        <div className="ft-stat">
          <b>{facts.wakes}×</b>
          <span>woke up</span>
        </div>
      </div>
      {recent && <Against night={night} recent={recent} />}
    </>
  );
}

const HEART_H = 64;

/** Heart rate through the night on the lanes' clock and window: lowest in deep sleep, up in REM.
 *  Held, it reads the slice under the finger beside its label. */
function NightHeart({
  heart,
  t0,
  ctl,
  cursor,
}: {
  heart: HeartSample[];
  t0: number;
  ctl: ReturnType<typeof useChartWindow>;
  cursor: number | null;
}) {
  const [box, width] = useWidth<HTMLDivElement>();
  const { a, b } = ctl.w;
  const all = heart.map((h) => ({ m: (Date.parse(h.at) - t0) / 60000, v: h.bpm }));
  // One slice either side of the window, so the line runs to both edges.
  const pts = all.filter((p) => p.m >= a - 10 && p.m <= b + 10);
  // The wrapper stays mounted while a zoom leaves too few slices, so its width stays measured.
  if (pts.length < 2 || width === 0) return <div className="sn-heart" ref={box} />;
  const lo = Math.min(...pts.map((p) => p.v)) - 2;
  const hi = Math.max(...pts.map((p) => p.v)) + 2;
  const X = (m: number) => ((m - a) / (b - a)) * width;
  const Y = (v: number) => 6 + (1 - (v - lo) / (hi - lo)) * (HEART_H - 18);
  const line: Pt[] = pts.map((p) => [X(p.m), Y(p.v)]);
  const low = pts.reduce((m, p) => (p.v < m.v ? p : m));
  const near =
    cursor === null
      ? undefined
      : all.reduce<(typeof all)[number] | undefined>(
          (m, p) =>
            Math.abs(p.m - cursor) <= 5 && (!m || Math.abs(p.m - cursor) < Math.abs(m.m - cursor))
              ? p
              : m,
          undefined,
        );
  const path = smoothPath(line);
  return (
    <div className="sn-heart" ref={box}>
      <span className="food-lab">
        Heart rate overnight
        {near && <b data-testid="sn-heart-held"> · {near.v} bpm</b>}
      </span>
      <svg
        width={width}
        height={HEART_H}
        viewBox={`0 0 ${width} ${HEART_H}`}
        role="img"
        aria-label={`Heart rate overnight, lowest ${low.v} bpm`}
      >
        <path
          className="sn-heart-area"
          d={`${path}L${line.at(-1)?.[0] ?? width},${HEART_H}L${line[0]?.[0] ?? 0},${HEART_H}Z`}
        />
        <path className="sn-heart-line" data-testid="sn-heart-line" d={path} />
        <text
          className="fb-axis sn-heart-low"
          x={Math.max(30, Math.min(width - 30, X(low.m)))}
          y={Math.min(HEART_H - 2, Y(low.v) + 12)}
          textAnchor="middle"
        >
          ▼ {low.v} bpm
        </text>
        {cursor !== null && (
          <line className="fb-cursor" x1={X(cursor)} x2={X(cursor)} y1={0} y2={HEART_H} />
        )}
      </svg>
    </div>
  );
}

const LANE_H = 22;
const LANE_GAP = 30;
const TOP = 22;

function Lanes({
  list,
  ctl,
  t0,
  cursor,
  onCursor,
  night,
}: {
  list: Stretch[];
  ctl: ReturnType<typeof useChartWindow>;
  t0: number;
  cursor: number | null;
  onCursor: (m: number | null) => void;
  night: Night;
}) {
  const uid = useId().replace(/:/g, "");
  const [box, width] = useWidth<HTMLDivElement>();
  const touch = useGestures({ ctl, insetLeft: 0, insetRight: 0, cursor, onCursor, outSpan: ctl.n });
  const { a, b } = ctl.w;
  const X = (m: number) => ((m - a) / (b - a)) * width;
  const laneY = (l: Lane) => TOP + LANES.indexOf(l) * (LANE_H + LANE_GAP);
  const axisY = laneY("deep") + LANE_H + 18;
  const H = axisY + 8;
  const at = (m: number) => new Date(t0 + m * 60000).toISOString();
  const held = cursor === null ? undefined : list.find((x) => cursor >= x.s && cursor < x.e);
  const step = b - a > 300 ? 120 : b - a > 150 ? 60 : b - a > 60 ? 30 : 10;
  const ticks: number[] = [];
  const startMin = new Date(t0).getHours() * 60 + new Date(t0).getMinutes();
  for (let m = Math.ceil((startMin + a) / step) * step - startMin; m < b; m += step) {
    if (X(m) > 70 && X(m) < width - 70) ticks.push(m);
  }
  return (
    <div className="sn-lanes" ref={box}>
      {held && (
        <output
          className="fb-readout"
          style={{ left: Math.max(4, Math.min(width - 4, X(cursor ?? 0))) }}
          data-edge={
            X(cursor ?? 0) < width * 0.25
              ? "start"
              : X(cursor ?? 0) > width * 0.75
                ? "end"
                : undefined
          }
        >
          {clockTime(at(held.s))} – {clockTime(at(held.e))} · {LANE_NAME[held.lane]}{" "}
          {minutesText(held.e - held.s)}
        </output>
      )}
      <div ref={touch} className="fb-touch">
        <svg
          width={width}
          height={H}
          viewBox={`0 0 ${width} ${H}`}
          role="img"
          aria-label="Sleep stages through the night"
        >
          <defs>
            <clipPath id={`${uid}c`}>
              <rect x={0} y={0} width={width} height={H} />
            </clipPath>
          </defs>
          {LANES.map((l) => (
            <g key={l}>
              <rect
                className="sn-track"
                x={0}
                y={laneY(l)}
                width={width}
                height={LANE_H}
                rx={LANE_H / 2}
              />
              <text className="sn-lane-name" x={2} y={laneY(l) - 7}>
                {LANE_NAME[l]}{" "}
                <tspan className="sn-lane-min">· {minutesText(night[MINUTES[l]] as number)}</tspan>
              </text>
            </g>
          ))}
          <g clipPath={`url(#${uid}c)`}>
            {list.slice(0, -1).map((x, i) => {
              const next = list[i + 1] as Stretch;
              const y1 = laneY(x.lane) + LANE_H / 2;
              const y2 = laneY(next.lane) + LANE_H / 2;
              return (
                <line
                  key={`j${x.s}`}
                  className={`sn-join sn-join-${next.lane}`}
                  x1={X(x.e)}
                  x2={X(x.e)}
                  y1={y1}
                  y2={y2}
                />
              );
            })}
            {list.map((x) => {
              const x1 = X(x.s);
              const w = Math.max(2, X(x.e) - x1);
              if (x1 > width || x1 + w < 0) return null;
              return (
                <rect
                  key={`s${x.s}`}
                  className={`sn-block sn-${x.lane}`}
                  data-testid="sn-block"
                  x={x1}
                  y={laneY(x.lane)}
                  width={w}
                  height={LANE_H}
                  rx={Math.min(7, w / 2)}
                />
              );
            })}
          </g>
          <text className="fb-axis" x={0} y={axisY}>
            {clockTime(at(a))}
          </text>
          {ticks.map((m) => (
            <text key={m} className="fb-axis" x={X(m)} y={axisY} textAnchor="middle">
              {clockTime(at(m))}
            </text>
          ))}
          <text className="fb-axis" x={width} y={axisY} textAnchor="end">
            {clockTime(at(b))}
          </text>
          {cursor !== null && (
            <line
              className="fb-cursor"
              x1={X(cursor)}
              x2={X(cursor)}
              y1={TOP - 4}
              y2={axisY - 12}
            />
          )}
        </svg>
      </div>
    </div>
  );
}

/** This night's minutes per stage as bars, a tick at the recent nights' average. */
function Against({ night, recent }: { night: Night; recent: TrendDay[] }) {
  const past = recent
    .filter((d) => d.date < night.night && d.deep_min != null)
    .slice(-COMPARE_NIGHTS);
  if (past.length < 3) return null;
  const mean = (l: Lane) =>
    past.reduce((s, d) => s + ((d[`${l}_min` as keyof TrendDay] as number | null) ?? 0), 0) /
    past.length;
  return (
    <div className="sn-against">
      <span className="food-lab">Against your last {past.length} nights</span>
      {LANES.map((l) => {
        const own = night[MINUTES[l]] as number;
        const avg = mean(l);
        const max = Math.max(own, avg) * 1.25 || 1;
        return (
          <div className="sn-vs" key={l}>
            <span>{LANE_NAME[l]}</span>
            <div className="sn-vs-track">
              <div className={`sn-vs-fill sn-${l}`} style={{ width: `${(own / max) * 100}%` }} />
              <div className="sn-vs-tick" style={{ left: `${(avg / max) * 100}%` }} />
            </div>
            <b>{minutesText(own)}</b>
          </div>
        );
      })}
      <div className="ft-legend">
        <span>
          <i className="sn-vs-key" />
          Average of those nights
        </span>
      </div>
    </div>
  );
}
