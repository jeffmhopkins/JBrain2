// The fingers on a pannable, pinchable plot (owner, 2026-12-22, for Box vitals; 2026-12-29,
// for the watched devices' lanes): two fingers pinch the window, one finger drags it, a
// double tap is the caller's reset, and on a desktop a trackpad pinch (ctrl + wheel) zooms
// and a sideways scroll drags. Vertical drags stay the page's (the caller sets
// touch-action: pan-y), so a plot never traps the scroll. The arithmetic is plotView's; this
// only measures fingers.
//
// A plot whose rows are buttons (a lane opens its device) still takes a tap: the pointer is
// captured only once a drag has moved or a pinch begun, and the click that would follow a
// drag is swallowed before it reaches a row.

import { type PointerEvent, type RefObject, useCallback, useEffect, useRef, useState } from "react";

import { type PlotBounds, type PlotView, panView, pinchView } from "./plotView";

/** How far a finger moves (px) before a touch is a drag rather than a tap. */
const TAP_SLOP = 6;
/** Two taps this close together (ms, px) are a double tap. */
const DOUBLE_TAP_MS = 300;
const DOUBLE_TAP_PX = 30;
/** A wheel quiet this long (ms) has stopped turning. */
const WHEEL_SETTLE_MS = 200;

export interface PlotGestureOptions {
  /** The window on screen, in the bounds' units. */
  view: PlotView;
  bounds: PlotBounds | undefined;
  /** Given (with bounds), the plot can be pinched and dragged. */
  onView: ((view: PlotView) => void) | undefined;
  /** The fingers lifted, or a wheel turn ended. */
  onSettle?: (() => void) | undefined;
  /** A double tap. */
  onReset?: (() => void) | undefined;
  /** The element whose width is the window's, when it is not the one taking the gestures
   *  (a day lane's strip sits between its name and its share). */
  measure?: RefObject<HTMLElement | null> | undefined;
}

export interface PlotGestures {
  /** Set on the element that takes the gestures. */
  ref: (el: HTMLElement | null) => void;
  /** Where `clientX` falls across the window, 0..1, or null before it is laid out. */
  frac: (clientX: number) => number | null;
  down: (e: PointerEvent<HTMLElement>) => void;
  /** False when the pointer is none of the gesture's fingers (a hovering mouse). */
  move: (e: PointerEvent<HTMLElement>) => boolean;
  up: (e: PointerEvent<HTMLElement>, canceled: boolean) => void;
  /** For pointerleave and lostpointercapture: a finger that left before it was captured
   *  (a mouse drag that never moved far enough) is let go, or it would stay down for good. */
  leave: (e: PointerEvent<HTMLElement>) => void;
  /** Swallows the click a drag or a pinch would otherwise end in. */
  clickCapture: (e: React.MouseEvent) => void;
  /** Whether fingers are on the plot now. */
  busy: () => boolean;
}

type Gesture =
  | { kind: "drag"; x: number; start: PlotView; moved: boolean }
  | { kind: "pinch"; gap: number; at: number; start: PlotView };

function capture(el: Element, id: number): void {
  try {
    el.setPointerCapture?.(id);
  } catch {
    // A pointer already lifted can't be captured; the gesture carries on without it.
  }
}

export function usePlotGestures(o: PlotGestureOptions): PlotGestures {
  const [el, setEl] = useState<HTMLElement | null>(null);
  const fingers = useRef(new Map<number, number>());
  const gesture = useRef<Gesture | null>(null);
  const lastTap = useRef({ at: 0, x: 0 });
  const swallow = useRef(false);
  const latest = useRef(o);
  latest.current = o;

  const rect = useCallback((): DOMRect | undefined => {
    const m = latest.current.measure?.current ?? el;
    return m?.getBoundingClientRect();
  }, [el]);
  const frac = useCallback(
    (clientX: number): number | null => {
      const r = rect();
      if (r === undefined || r.width === 0) return null;
      return (clientX - r.left) / r.width;
    },
    [rect],
  );
  const pinchOf = (): { gap: number; at: number } | null => {
    const [a, b] = [...fingers.current.values()];
    if (a === undefined || b === undefined) return null;
    const at = frac((a + b) / 2);
    return at === null ? null : { gap: Math.max(Math.abs(a - b), 1), at };
  };
  const on = (): boolean =>
    latest.current.onView !== undefined && latest.current.bounds !== undefined;

  const drop = (id: number): void => {
    fingers.current.delete(id);
    if (fingers.current.size === 0) gesture.current = null;
  };

  const down = (e: PointerEvent<HTMLElement>): void => {
    if (!on()) return;
    // A right or middle press is no drag.
    if (e.pointerType === "mouse" && e.button !== 0) return;
    swallow.current = false;
    // A third finger or a palm during a pinch is ignored: the pinch is measured between two.
    if (fingers.current.size >= 2) return;
    fingers.current.set(e.pointerId, e.clientX);
    const p = fingers.current.size === 2 ? pinchOf() : null;
    if (p !== null) {
      for (const id of fingers.current.keys()) capture(e.currentTarget, id);
      gesture.current = { kind: "pinch", ...p, start: latest.current.view };
    } else {
      gesture.current = { kind: "drag", x: e.clientX, start: latest.current.view, moved: false };
    }
  };

  const move = (e: PointerEvent<HTMLElement>): boolean => {
    const { onView, bounds } = latest.current;
    if (onView === undefined || bounds === undefined || !fingers.current.has(e.pointerId))
      return false;
    // A mouse whose button came up outside the plot, where its pointerup never reached us.
    if (e.pointerType === "mouse" && e.buttons === 0) {
      drop(e.pointerId);
      return false;
    }
    fingers.current.set(e.pointerId, e.clientX);
    const g = gesture.current;
    if (g?.kind === "pinch") {
      const p = pinchOf();
      if (p !== null) onView(pinchView(g.start, bounds, g.gap / p.gap, g.at, p.at));
      return true;
    }
    if (g?.kind !== "drag") return true;
    if (!g.moved && Math.abs(e.clientX - g.x) > TAP_SLOP) {
      g.moved = true;
      capture(e.currentTarget, e.pointerId);
    }
    const w = rect()?.width ?? 0;
    if (g.moved && w > 0) onView(panView(g.start, bounds, (e.clientX - g.x) / w));
    return true;
  };

  const up = (e: PointerEvent<HTMLElement>, canceled: boolean): void => {
    if (!fingers.current.delete(e.pointerId)) return;
    const g = gesture.current;
    if (g !== null && (g.kind === "pinch" || g.moved)) swallow.current = true;
    if (fingers.current.size > 0) {
      // One finger of a pinch lifted: the other carries on as a drag from where it is.
      const [[, x] = [0, 0]] = [...fingers.current.entries()];
      gesture.current = { kind: "drag", x, start: latest.current.view, moved: true };
      return;
    }
    gesture.current = null;
    latest.current.onSettle?.();
    if (canceled || g?.kind !== "drag" || g.moved) return;
    const prev = lastTap.current;
    if (e.timeStamp - prev.at < DOUBLE_TAP_MS && Math.abs(e.clientX - prev.x) < DOUBLE_TAP_PX) {
      lastTap.current = { at: 0, x: 0 };
      latest.current.onReset?.();
      return;
    }
    lastTap.current = { at: e.timeStamp, x: e.clientX };
  };

  const leave = (e: PointerEvent<HTMLElement>): void => {
    const g = gesture.current;
    if (!fingers.current.has(e.pointerId) || g === null) return;
    if (g.kind === "drag" && !g.moved) drop(e.pointerId);
  };

  const clickCapture = (e: React.MouseEvent): void => {
    if (!swallow.current) return;
    swallow.current = false;
    // A keyboard's click (detail 0) is never the end of a drag.
    if (e.detail === 0) return;
    e.preventDefault();
    e.stopPropagation();
  };

  // A wheel listener has to be registered by hand to be allowed to cancel the page's own
  // scroll (React's is passive). Only a pinch (ctrl) or a sideways scroll is taken: a plain
  // vertical wheel scrolls the page past the plot as it always did.
  useEffect(() => {
    if (el === null) return;
    let settle: ReturnType<typeof setTimeout> | null = null;
    const wheel = (e: WheelEvent): void => {
      const { view: v, bounds: b, onView: set } = latest.current;
      if (set === undefined || b === undefined) return;
      const f = frac(e.clientX) ?? 0.5;
      if (e.ctrlKey) set(pinchView(v, b, Math.exp(e.deltaY / 100), f, f));
      else if (Math.abs(e.deltaX) > Math.abs(e.deltaY))
        set(panView(v, b, -e.deltaX / Math.max(rect()?.width ?? 0, 1)));
      else return;
      e.preventDefault();
      // A wheel has no lift-off: it has settled once it stops turning.
      if (settle !== null) clearTimeout(settle);
      settle = setTimeout(() => latest.current.onSettle?.(), WHEEL_SETTLE_MS);
    };
    // pan-y leaves vertical panning to the browser whatever the finger count, so a pinch
    // whose midpoint drifts up or down could become a page scroll and cancel the pinch.
    const touch = (e: TouchEvent): void => {
      if (latest.current.onView !== undefined && e.touches.length >= 2) e.preventDefault();
    };
    el.addEventListener("wheel", wheel, { passive: false });
    el.addEventListener("touchmove", touch, { passive: false });
    return () => {
      if (settle !== null) clearTimeout(settle);
      el.removeEventListener("wheel", wheel);
      el.removeEventListener("touchmove", touch);
    };
  }, [el, frac, rect]);

  return {
    ref: setEl,
    frac,
    down,
    move,
    up,
    leave,
    clickCapture,
    busy: () => gesture.current !== null,
  };
}
