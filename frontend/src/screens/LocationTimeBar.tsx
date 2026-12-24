// The location screen's time bar (owner 2026-12-24: "pinch zoomable and scrollable so that
// I can easily go to the time that I want in a range"). Pinch or wheel zooms around the
// fingers, a drag on the bar scrolls it, a tap jumps there, and the white handle still
// drags the time itself.

import { type PointerEvent as ReactPointerEvent, useEffect, useRef, useState } from "react";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
/** The closest the bar zooms: ten minutes across the whole width. */
export const MIN_SPAN = 10 * MINUTE;
/** A finger that moves less than this before lifting is a tap, not a scroll. */
const TAP_SLOP_PX = 6;

export interface View {
  from: number;
  to: number;
}

export interface Band {
  key: string;
  start: number;
  end: number;
  className: string;
}

/** Keep a view inside the bounds without changing its span (unless it can't fit). */
export function clampView(v: View, lo: number, hi: number): View {
  const span = Math.min(v.to - v.from, hi - lo);
  let from = Math.max(lo, Math.min(v.from, hi - span));
  if (!Number.isFinite(from)) from = lo;
  return { from, to: from + span };
}

/** Zoom by `factor` (>1 zooms in) keeping time `anchor` where it is on screen. */
export function zoomView(v: View, lo: number, hi: number, anchor: number, factor: number): View {
  const span = v.to - v.from;
  const next = Math.max(Math.min(MIN_SPAN, hi - lo), Math.min(hi - lo, span / factor));
  const at = span > 0 ? (anchor - v.from) / span : 0.5;
  return clampView({ from: anchor - at * next, to: anchor - at * next + next }, lo, hi);
}

export function panView(v: View, lo: number, hi: number, dt: number): View {
  return clampView({ from: v.from + dt, to: v.to + dt }, lo, hi);
}

const STEPS = [
  15 * MINUTE,
  30 * MINUTE,
  HOUR,
  2 * HOUR,
  3 * HOUR,
  6 * HOUR,
  12 * HOUR,
  DAY,
  2 * DAY,
  7 * DAY,
];

/** Axis marks for a view: about four, on round local times. */
export function ticks(v: View): { t: number; label: string }[] {
  const span = v.to - v.from;
  const step = STEPS.find((s) => span / s <= 5) ?? 7 * DAY;
  const out: { t: number; label: string }[] = [];
  // Walk local time, so marks land on local hours and midnights across a DST change.
  const d = new Date(v.from);
  if (step >= DAY) d.setHours(0, 0, 0, 0);
  else {
    const stepMin = step / MINUTE;
    const minutes = d.getHours() * 60 + d.getMinutes();
    d.setHours(0, Math.floor(minutes / stepMin) * stepMin, 0, 0);
  }
  for (let guard = 0; guard < 40 && d.getTime() <= v.to; guard++) {
    const t = d.getTime();
    if (t >= v.from) out.push({ t, label: tickLabel(d, step) });
    if (step >= DAY) d.setDate(d.getDate() + step / DAY);
    else {
      // On the wall clock, so a 23-hour day still marks Noon; a fall-back hour that would
      // repeat a time steps on in absolute time instead.
      d.setMinutes(d.getMinutes() + step / MINUTE);
      if (d.getTime() <= t) d.setTime(t + step);
    }
  }
  return out;
}

/** "Tue 22": built by hand, since the locale's own order for these two parts reads "22 Tue". */
export function dayLabel(d: Date): string {
  return `${d.toLocaleDateString([], { weekday: "short" })} ${d.getDate()}`;
}

function tickLabel(d: Date, step: number): string {
  const midnight = d.getHours() === 0 && d.getMinutes() === 0;
  if (step >= DAY || (midnight && step >= 3 * HOUR)) {
    return dayLabel(d);
  }
  if (midnight) return "12 AM";
  if (d.getHours() === 12 && d.getMinutes() === 0) return "Noon";
  return d.toLocaleTimeString([], {
    hour: "numeric",
    ...(d.getMinutes() === 0 ? {} : { minute: "2-digit" }),
  });
}

type Gesture =
  | { kind: "none" }
  | { kind: "scrub" }
  | { kind: "press"; x: number; view: View; moved: boolean }
  | { kind: "pinch"; ids: [number, number]; d0: number; view: View; anchor: number; mid0: number };

export function TimeBar({
  start,
  end,
  limit,
  value,
  bands,
  label,
  valueText,
  step,
  onChange,
}: {
  /** The whole range the bar can show. */
  start: number;
  end: number;
  /** The latest time that can be picked (now, on today). */
  limit: number;
  value: number;
  bands: Band[];
  label: string;
  valueText: string;
  /** The arrow keys' step. */
  step: number;
  onChange: (t: number) => void;
}) {
  const [view, setView] = useState<View>({ from: start, to: end });
  const track = useRef<HTMLDivElement>(null);
  const pointers = useRef(new Map<number, number>());
  const gesture = useRef<Gesture>({ kind: "none" });

  // A new day or span starts zoomed all the way out.
  useEffect(() => {
    setView({ from: start, to: end });
  }, [start, end]);

  // A time picked from outside (a tapped stop) that is off the zoomed bar scrolls it into view.
  useEffect(() => {
    setView((v) =>
      value >= v.from && value <= v.to
        ? v
        : clampView(
            { from: value - (v.to - v.from) / 2, to: value + (v.to - v.from) / 2 },
            start,
            end,
          ),
    );
  }, [value, start, end]);

  const span = view.to - view.from;
  const pick = (t: number) => onChange(Math.round(Math.max(start, Math.min(t, limit, end))));
  const width = () => track.current?.getBoundingClientRect().width || 1;
  const left = () => track.current?.getBoundingClientRect().left ?? 0;
  const timeAt = (x: number, v: View = view) => v.from + ((x - left()) / width()) * (v.to - v.from);
  const pct = (t: number) => ((t - view.from) / span) * 100;

  // The wheel (a mouse, or a trackpad's pinch, which arrives as a ctrl-wheel) zooms and its
  // sideways part scrolls. Non-passive, so the page doesn't scroll or zoom with it.
  const latest = useRef({ start, end });
  latest.current = { start, end };
  useEffect(() => {
    const el = track.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      const { start: lo, end: hi } = latest.current;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const w = r.width || 1;
      // Updaters, so a burst of wheel events in one frame adds up instead of each one
      // starting from the same stale view.
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        setView((v) => panView(v, lo, hi, (e.deltaX / w) * (v.to - v.from)));
        return;
      }
      const frac = (e.clientX - r.left) / w;
      setView((v) =>
        zoomView(v, lo, hi, v.from + frac * (v.to - v.from), Math.exp(-e.deltaY / 200)),
      );
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  function down(e: ReactPointerEvent<HTMLDivElement>): void {
    // Only the main mouse button: a right-click's menu can swallow its pointerup.
    if (e.pointerType === "mouse" && e.button !== 0) return;
    track.current?.setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, e.clientX);
    const xs = [...pointers.current.values()];
    if (xs.length === 2 && gesture.current.kind !== "pinch") {
      const [a = 0, b = 0] = xs;
      const [ia = 0, ib = 0] = [...pointers.current.keys()];
      const mid = (a + b) / 2;
      gesture.current = {
        kind: "pinch",
        ids: [ia, ib],
        d0: Math.max(1, Math.abs(a - b)),
        view,
        anchor: timeAt(mid),
        mid0: mid,
      };
    } else if (xs.length === 1) {
      const onHandle = (e.target as HTMLElement).closest?.(".lr-tb-handle");
      gesture.current = onHandle
        ? { kind: "scrub" }
        : { kind: "press", x: e.clientX, view, moved: false };
    }
  }

  function move(e: ReactPointerEvent<HTMLDivElement>): void {
    if (!pointers.current.has(e.pointerId)) return;
    if (e.pointerType === "mouse" && e.buttons === 0) {
      up(e, true);
      return;
    }
    pointers.current.set(e.pointerId, e.clientX);
    const g = gesture.current;
    // Held to the visible bar: past its edge the time would leave the view, the view would
    // follow it, and the next move would push it further, running away from the finger.
    if (g.kind === "scrub") pick(Math.max(view.from, Math.min(timeAt(e.clientX), view.to)));
    else if (g.kind === "press") {
      const dx = e.clientX - g.x;
      if (!g.moved && Math.abs(dx) < TAP_SLOP_PX) return;
      g.moved = true;
      // The bar follows the finger: dragging right shows earlier times.
      setView(panView(g.view, start, end, (-dx / width()) * (g.view.to - g.view.from)));
    } else if (g.kind === "pinch") {
      const a = pointers.current.get(g.ids[0]) ?? 0;
      const b = pointers.current.get(g.ids[1]) ?? 0;
      const mid = (a + b) / 2;
      const zoomed = zoomView(g.view, start, end, g.anchor, Math.abs(a - b) / g.d0);
      const zspan = zoomed.to - zoomed.from;
      setView(panView(zoomed, start, end, (-(mid - g.mid0) / width()) * zspan));
    }
  }

  function up(e: ReactPointerEvent<HTMLDivElement>, cancelled: boolean): void {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.delete(e.pointerId);
    const g = gesture.current;
    if (!cancelled && g.kind === "press" && !g.moved) pick(timeAt(e.clientX, g.view));
    // A third finger lifting leaves the pinch going; one of the pinch's own ends it, and
    // the finger left behind doesn't start a scroll.
    if (g.kind === "pinch" && !g.ids.includes(e.pointerId)) return;
    gesture.current = { kind: "none" };
  }

  function key(e: React.KeyboardEvent): void {
    const by: Record<string, number> = {
      ArrowLeft: -step,
      ArrowDown: -step,
      ArrowRight: step,
      ArrowUp: step,
      PageDown: -HOUR,
      PageUp: HOUR,
    };
    if (e.key in by) pick(value + (by[e.key] ?? 0));
    else if (e.key === "Home") pick(start);
    else if (e.key === "End") pick(Math.min(limit, end));
    else if (e.key === "+" || e.key === "=") setView(zoomView(view, start, end, value, 2));
    else if (e.key === "-") setView(zoomView(view, start, end, value, 0.5));
    else return;
    e.preventDefault();
  }

  const zoomed = span < end - start - MINUTE;
  const handleAt = pct(value);

  return (
    <div className="lr-tb">
      <div
        ref={track}
        className="lr-tb-track"
        data-testid="time-bar"
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={(e) => up(e, false)}
        onPointerCancel={(e) => up(e, true)}
      >
        <div className="lr-band" aria-hidden="true">
          {bands.map((b) => {
            const s = Math.max(b.start, view.from);
            const t = Math.min(b.end, view.to);
            if (t <= s) return null;
            return (
              <i
                key={b.key}
                className={b.className}
                style={{ left: `${pct(s)}%`, width: `${((t - s) / span) * 100}%` }}
              />
            );
          })}
        </div>
        <div
          className={`lr-tb-handle${handleAt < 0 || handleAt > 100 ? " lr-tb-away" : ""}`}
          role="slider"
          tabIndex={0}
          aria-label={label}
          aria-valuemin={start}
          aria-valuemax={Math.min(limit, end)}
          aria-valuenow={value}
          aria-valuetext={valueText}
          // Scrolled off the bar it waits at the edge, dimmed, so it stays reachable.
          style={{ left: `${Math.max(0, Math.min(100, handleAt))}%` }}
          onKeyDown={key}
        >
          <i />
        </div>
      </div>
      <div className="lr-tb-axis" aria-hidden="true">
        {ticks(view).map((k) => {
          const at = pct(k.t);
          // A mark at either end hangs inward, so its label isn't cut off by the edge.
          const edge = at < 8 ? " lr-tb-l" : at > 92 ? " lr-tb-r" : "";
          return (
            <span key={k.t} className={edge.trim() || undefined} style={{ left: `${at}%` }}>
              {k.label}
            </span>
          );
        })}
      </div>
      {zoomed && (
        <button
          type="button"
          className="lr-tb-reset"
          onClick={() => setView({ from: start, to: end })}
        >
          Zoom out
        </button>
      )}
    </div>
  );
}
