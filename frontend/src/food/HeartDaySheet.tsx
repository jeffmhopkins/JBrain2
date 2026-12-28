// One day's heart rate, midnight to midnight, opened from Today's resting heart rate or the
// heart card on Trends (owner, 2026-12-28: "match Google Health's detail"). The phone sends one
// average a minute, so the line holds the day's walks and stairs, not a smoothed hump. Pinch to
// zoom into an hour, hold to read a minute. Under it the day's resting, lowest, average and
// highest.

import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { type Pt, smoothPath } from "./bands";
import { useChartWindow, useGestures, useWidth } from "./chartWindow";
import { clockTime, dayTitle, localDate, shiftDate, tzOffsetMinutes } from "./format";
import type { HeartLine } from "./types";

/** The narrowest zoom: half an hour, thirty slices. */
const MIN_SPAN = 30;
const H = 170;
// Room above the plot for the peak's label.
const TOP = 24;
const AXIS = 22;

export function HeartDaySheet({ date: initial, onClose }: { date: string; onClose: () => void }) {
  const today = localDate();
  const [date, setDate] = useState(initial);
  // null: the read failed, which is not a day with no heart rate.
  const [line, setLine] = useState<HeartLine | null | undefined>(undefined);
  useEffect(() => {
    let gone = false;
    setLine(undefined);
    const { t0, t1 } = dayBounds(date);
    api
      .foodHeartDay(date, tzOffsetMinutes(t0), tzOffsetMinutes(t1))
      .then((d) => !gone && setLine(d))
      .catch(() => !gone && setLine(null));
    return () => {
      gone = true;
    };
  }, [date]);
  const title = date === today ? "Heart rate today" : `Heart rate · ${dayTitle(date, today)}`;
  const has = (line?.samples.length ?? 0) > 1;
  return (
    <Sheet title={title} onClose={onClose}>
      <div className="sn hd">
        <div className="sn-head">
          <button
            type="button"
            className="sn-nav"
            aria-label="Day before"
            onClick={() => setDate(shiftDate(date, -1))}
          >
            ‹
          </button>
          <div className="sn-title">
            {line && line.resting_bpm !== null ? (
              <>
                <span className="food-lab">Resting</span>
                <span className="food-mid">
                  {line.resting_bpm}
                  <small>bpm</small>
                </span>
              </>
            ) : (
              <span className="food-weight-none">
                {line === undefined
                  ? "Loading…"
                  : line === null
                    ? "Couldn't load this day's heart rate"
                    : has
                      ? "No resting rate for this day"
                      : "No heart rate on record for this day"}
              </span>
            )}
          </div>
          <button
            type="button"
            className="sn-nav"
            aria-label="Day after"
            disabled={date >= today}
            onClick={() => setDate(shiftDate(date, 1))}
          >
            ›
          </button>
        </div>
        {line && has && <DayLine key={date} date={date} line={line} />}
        {line && (line.min_bpm !== null || line.max_bpm !== null) && (
          <div className="sn-stats hd-stats">
            <div className="ft-stat">
              <b>{line.min_bpm ?? "–"}</b>
              <span>lowest</span>
            </div>
            <div className="ft-stat">
              <b>{line.avg_bpm ?? "–"}</b>
              <span>average</span>
            </div>
            <div className="ft-stat">
              <b>{line.max_bpm ?? "–"}</b>
              <span>highest</span>
            </div>
          </div>
        )}
      </div>
    </Sheet>
  );
}

/** The day's local midnight and the next, and the minutes between: 1,380 or 1,500 on a DST day. */
export function dayBounds(date: string): { t0: Date; t1: Date; minutes: number } {
  const [y = 0, mo = 1, d = 1] = date.split("-").map(Number);
  const t0 = new Date(y, mo - 1, d);
  const t1 = new Date(y, mo - 1, d + 1);
  return { t0, t1, minutes: Math.round((t1.getTime() - t0.getTime()) / 60000) };
}

/** The slices as minutes after the day's local midnight, inside the day. */
export function dayPoints(date: string, line: HeartLine): { m: number; v: number }[] {
  const { t0, minutes } = dayBounds(date);
  return line.samples
    .map((s) => ({ m: (Date.parse(s.at) - t0.getTime()) / 60000, v: s.bpm }))
    .filter((p) => p.m >= 0 && p.m < minutes);
}

function DayLine({ date, line }: { date: string; line: HeartLine }) {
  const all = useMemo(() => dayPoints(date, line), [date, line]);
  const { t0: start, minutes } = dayBounds(date);
  const ctl = useChartWindow(minutes, { a: 0, b: minutes }, MIN_SPAN);
  const [cursor, setCursor] = useState<number | null>(null);
  const [box, width] = useWidth<HTMLDivElement>();
  const touch = useGestures({
    ctl,
    insetLeft: 0,
    insetRight: 0,
    cursor,
    onCursor: setCursor,
    outSpan: ctl.n,
  });
  const { a, b } = ctl.w;
  // One slice either side of the window, so the line runs to both edges.
  const pts = all.filter((p) => p.m >= a - 2 && p.m <= b + 2);
  const t0 = start.getTime();
  const at = (m: number) => new Date(t0 + m * 60000).toISOString();
  const X = (m: number) => ((m - a) / (b - a)) * width;
  const lo = pts.length > 0 ? Math.min(...pts.map((p) => p.v)) - 3 : 40;
  const hi = pts.length > 0 ? Math.max(...pts.map((p) => p.v)) + 3 : 120;
  const plotH = H - TOP - AXIS;
  const Y = (v: number) => TOP + (1 - (v - lo) / (hi - lo)) * plotH;
  const path = smoothPath(pts.map((p): Pt => [X(p.m), Y(p.v)]));
  const near =
    cursor === null
      ? undefined
      : all.reduce<(typeof all)[number] | undefined>(
          (m, p) =>
            Math.abs(p.m - cursor) <= 3 && (!m || Math.abs(p.m - cursor) < Math.abs(m.m - cursor))
              ? p
              : m,
          undefined,
        );
  const shown = pts.filter((p) => p.m >= a && p.m <= b);
  const peak = shown.length > 0 ? shown.reduce((m, p) => (p.v > m.v ? p : m)) : undefined;
  const span = b - a;
  const step = span > 720 ? 360 : span > 360 ? 180 : span > 120 ? 60 : span > 60 ? 15 : 10;
  // By the wall clock, so a DST day's ticks still fall on the hour.
  const ticks: number[] = [];
  // A spring-forward day's skipped hour lands on the hour after it: one tick there, not two.
  for (let wall = 0; wall <= 1500; wall += step) {
    const m =
      (new Date(start.getFullYear(), start.getMonth(), start.getDate(), 0, wall).getTime() - t0) /
      60000;
    if (m <= (ticks.at(-1) ?? -1)) continue;
    if (m >= a && m < b && X(m) > 24 && X(m) < width - 24) ticks.push(m);
  }
  return (
    <>
      <div className="hd-line fb-rose" ref={box}>
        {near && cursor !== null && (
          <output
            className="fb-readout"
            data-testid="hd-held"
            style={{ left: Math.max(4, Math.min(width - 4, X(near.m))) }}
            data-edge={
              X(near.m) < width * 0.25 ? "start" : X(near.m) > width * 0.75 ? "end" : undefined
            }
          >
            {clockTime(at(near.m))} · {near.v} bpm
          </output>
        )}
        <div
          ref={touch}
          className="fb-touch"
          role="application"
          aria-label="Heart rate through the day, arrow keys read a minute"
          // biome-ignore lint/a11y/noNoninteractiveTabindex: keyboard-operable like BandChart (←/→ step the minute, Esc lets go)
          tabIndex={0}
        >
          <svg
            width={width}
            height={H}
            viewBox={`0 0 ${width} ${H}`}
            role="img"
            aria-label={`Heart rate through the day, ${line.min_bpm ?? lo} to ${line.max_bpm ?? hi} bpm`}
          >
            {pts.length > 1 && (
              <>
                <path
                  className="sn-heart-area"
                  d={`${path}L${X(pts.at(-1)?.m ?? b)},${TOP + plotH}L${X(pts[0]?.m ?? a)},${TOP + plotH}Z`}
                />
                <path className="sn-heart-line" data-testid="hd-line" d={path} />
              </>
            )}
            {peak && (
              <text
                className="fb-axis sn-heart-low"
                x={Math.max(30, Math.min(width - 30, X(peak.m)))}
                y={Y(peak.v) - 8}
                textAnchor="middle"
              >
                ▲ {peak.v}
              </text>
            )}
            {ticks.map((m) => (
              <text key={m} className="fb-axis" x={X(m)} y={H - 6} textAnchor="middle">
                {clockTime(at(m))}
              </text>
            ))}
            {cursor !== null && (
              <line className="fb-cursor" x1={X(cursor)} x2={X(cursor)} y1={TOP} y2={TOP + plotH} />
            )}
          </svg>
        </div>
      </div>
      <p className="ft-readout-hint">Pinch to zoom into the day · hold to read a minute</p>
    </>
  );
}
