// The shared window the Trends band charts and the sleep night's lanes look through, and the touch
// grammar that moves it (mocks/food-tracker/trends-graphs): drag pans, two fingers pinch around
// their midpoint, a flick coasts, a hold scrubs a cursor, a tap sets or clears it, a double-tap
// zooms in. Wheel and ctrl+wheel (a trackpad pinch) do the same on a desktop. Every chart on a
// screen shares one window, so they pan together. `touch-action: pan-y` on the element keeps
// vertical page scroll with the browser.

import { useCallback, useEffect, useRef, useState } from "react";
import { type Window, clampWindow, zoomWindow } from "./bands";

const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

export interface WindowControl {
  w: Window;
  /** The window as of now, ahead of the render that will show it (a gesture reads this). */
  live: () => Window;
  n: number;
  minSpan: number;
  /** Jump to a window now (mid-gesture). */
  set: (w: Window) => void;
  /** Ease to a window (the span chips, a double-tap); a jump under reduced motion. */
  animateTo: (w: Window) => void;
  /** Coast at `perFrame` days a frame, slowing to a stop. */
  fling: (perFrame: number) => void;
}

export function useChartWindow(n: number, initial: Window, minSpan: number): WindowControl {
  const [w, setW] = useState<Window>(() => clampWindow(initial, n, minSpan));
  const cur = useRef(w);
  const raf = useRef(0);
  const stop = useCallback(() => {
    cancelAnimationFrame(raf.current);
    raf.current = 0;
  }, []);
  const put = useCallback(
    (next: Window) => {
      cur.current = clampWindow(next, n, minSpan);
      setW(cur.current);
    },
    [n, minSpan],
  );
  const set = useCallback(
    (next: Window) => {
      stop();
      put(next);
    },
    [put, stop],
  );
  const animateTo = useCallback(
    (to: Window) => {
      stop();
      const goal = clampWindow(to, n, minSpan);
      if (reducedMotion()) return put(goal);
      const step = () => {
        const c = cur.current;
        const a = c.a + (goal.a - c.a) * 0.22;
        const b = c.b + (goal.b - c.b) * 0.22;
        const done = Math.abs(goal.a - a) + Math.abs(goal.b - b) < 0.02;
        put(done ? goal : { a, b });
        raf.current = done ? 0 : requestAnimationFrame(step);
      };
      raf.current = requestAnimationFrame(step);
    },
    [n, minSpan, put, stop],
  );
  const fling = useCallback(
    (perFrame: number) => {
      stop();
      if (reducedMotion() || Math.abs(perFrame) < 0.02) return;
      let v = perFrame;
      const step = () => {
        const c = cur.current;
        const next = clampWindow({ a: c.a + v, b: c.b + v }, n, minSpan);
        const blocked = next.a === c.a;
        put(next);
        v *= 0.93;
        raf.current = blocked || Math.abs(v) < 0.01 ? 0 : requestAnimationFrame(step);
      };
      raf.current = requestAnimationFrame(step);
    },
    [n, minSpan, put, stop],
  );
  // A new span of data (a reload with more days) re-clamps the window.
  useEffect(() => put(cur.current), [put]);
  useEffect(() => stop, [stop]);
  const live = useCallback(() => cur.current, []);
  return { w, live, n, minSpan, set, animateTo, fling };
}

export interface GestureOptions {
  ctl: WindowControl;
  /** The plot's inset inside the element, in CSS px: where day `w.a` and `w.b` sit. */
  insetLeft: number;
  insetRight: number;
  cursor: number | null;
  onCursor: (at: number | null) => void;
  /** Double-tap zooms in to this many times narrower, or back out to `outSpan` when already
   *  at the narrowest. */
  outSpan: number;
  /** At a window this many days wide or narrower, the cursor is where the finger is, not the
   *  day it falls in: zoomed to hours, Trends reads a minute, not a day. */
  fineBelow?: number | undefined;
}

const HOLD_MS = 280;
const TAP_MS = 250;
const SLOP_PX = 6;

/** Binds the grammar to an element; returns the cleanup. Options are read through a ref so a
 *  re-render never re-binds mid-gesture. */
export function bindGestures(el: HTMLElement, opts: { current: GestureOptions }): () => void {
  const pts = new Map<number, PointerEvent>();
  let start: { w: Window; x: number; dist?: number; mid?: number } | null = null;
  let moved = false;
  let scrub = false;
  let holdT: ReturnType<typeof setTimeout> | undefined;
  let downAt = 0;
  let lastTap = 0;
  let trail: Array<[number, number]> = [];

  const plot = () => {
    const r = el.getBoundingClientRect();
    const { insetLeft, insetRight } = opts.current;
    return { left: r.left + insetLeft, width: Math.max(1, r.width - insetLeft - insetRight) };
  };
  const frac = (x: number) => {
    const p = plot();
    return (x - p.left) / p.width;
  };
  const at = (x: number, w = opts.current.ctl.live()) => w.a + frac(x) * (w.b - w.a);
  const fine = () => {
    const { fineBelow, ctl } = opts.current;
    const w = ctl.live();
    return fineBelow !== undefined && w.b - w.a <= fineBelow;
  };
  const day = (x: number) => {
    const { n } = opts.current.ctl;
    if (fine()) return Math.max(0, Math.min(n - 1e-6, at(x)));
    return Math.max(0, Math.min(n - 1, Math.floor(at(x))));
  };
  const pair = () => [...pts.values()] as [PointerEvent, PointerEvent];

  const down = (e: PointerEvent) => {
    el.setPointerCapture?.(e.pointerId);
    pts.set(e.pointerId, e);
    clearTimeout(holdT);
    const { ctl } = opts.current;
    if (pts.size === 1) {
      moved = false;
      scrub = false;
      downAt = performance.now();
      trail = [[downAt, e.clientX]];
      // Catching a coasting or easing window stops it where it is.
      ctl.set(ctl.live());
      start = { w: ctl.live(), x: e.clientX };
      holdT = setTimeout(() => {
        if (moved) return;
        scrub = true;
        opts.current.onCursor(day(e.clientX));
      }, HOLD_MS);
    } else {
      scrub = false;
      moved = true;
      pinchFrom();
    }
  };

  /** A pinch measured from the first two fingers down, from the window as it is now. */
  const pinchFrom = () => {
    const [p, q] = pair();
    start = {
      w: opts.current.ctl.live(),
      x: 0,
      dist: Math.abs(p.clientX - q.clientX) || 1,
      mid: frac((p.clientX + q.clientX) / 2),
    };
  };

  const move = (e: PointerEvent) => {
    if (!pts.has(e.pointerId) || !start) return;
    pts.set(e.pointerId, e);
    const { ctl, onCursor } = opts.current;
    if (pts.size === 1) {
      const dx = e.clientX - start.x;
      if (Math.abs(dx) > SLOP_PX) moved = true;
      if (scrub) {
        onCursor(day(e.clientX));
        return;
      }
      if (!moved) return;
      clearTimeout(holdT);
      const shift = (-dx / plot().width) * (start.w.b - start.w.a);
      ctl.set({ a: start.w.a + shift, b: start.w.b + shift });
      trail.push([performance.now(), e.clientX]);
      if (trail.length > 6) trail.shift();
    } else if (pts.size >= 2 && start.dist !== undefined && start.mid !== undefined) {
      const [p, q] = pair();
      const dist = Math.abs(p.clientX - q.clientX) || 1;
      const anchorDay = start.w.a + start.mid * (start.w.b - start.w.a);
      const span = Math.min(
        ctl.n,
        Math.max(ctl.minSpan, (start.w.b - start.w.a) * (start.dist / dist)),
      );
      const f = frac((p.clientX + q.clientX) / 2);
      ctl.set({ a: anchorDay - f * span, b: anchorDay - f * span + span });
    }
  };

  const up = (e: PointerEvent) => {
    if (!pts.has(e.pointerId)) return;
    pts.delete(e.pointerId);
    clearTimeout(holdT);
    const { ctl, onCursor, cursor, outSpan } = opts.current;
    if (pts.size === 1) {
      // One finger left after a pinch: carry on as a pan from here.
      const [rest] = [...pts.values()] as [PointerEvent];
      start = { w: ctl.live(), x: rest.clientX };
      trail = [];
      return;
    }
    if (pts.size) {
      // A third finger lifted: the pinch goes on between the two left, from here.
      pinchFrom();
      return;
    }
    const now = performance.now();
    if (scrub) {
      scrub = false;
      return;
    }
    if (moved) {
      const first = trail[0];
      const last = trail[trail.length - 1];
      if (first && last && last !== first && now - last[0] < 80) {
        const pxPerMs = (last[1] - first[1]) / Math.max(1, last[0] - first[0]);
        ctl.fling(((-pxPerMs * 16) / plot().width) * (ctl.live().b - ctl.live().a));
      }
      return;
    }
    if (e.type === "pointercancel" || now - downAt > TAP_MS) return;
    if (now - lastTap < 300) {
      lastTap = 0;
      const span = ctl.live().b - ctl.live().a;
      const next = span <= ctl.minSpan * 1.5 ? outSpan : span / 2;
      onCursor(null);
      ctl.animateTo(zoomWindow(ctl.live(), next / span, frac(e.clientX), ctl.n, ctl.minSpan));
      return;
    }
    lastTap = now;
    const d = day(e.clientX);
    const w = ctl.live();
    // Fine, a tap near the cursor clears it, as a tap on its day does otherwise.
    const same = fine()
      ? cursor !== null && Math.abs(cursor - d) < (w.b - w.a) * 0.04
      : cursor === d;
    onCursor(same ? null : d);
  };

  const wheel = (e: WheelEvent) => {
    const { ctl } = opts.current;
    const span = ctl.live().b - ctl.live().a;
    if (e.ctrlKey || Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      // Plain vertical wheel scrolls the page; only a pinch (ctrl) zooms.
      if (!e.ctrlKey) return;
      e.preventDefault();
      ctl.set(
        zoomWindow(ctl.live(), Math.exp(e.deltaY * 0.01), frac(e.clientX), ctl.n, ctl.minSpan),
      );
    } else {
      e.preventDefault();
      const shift = (e.deltaX / plot().width) * span;
      ctl.set({ a: ctl.live().a + shift, b: ctl.live().b + shift });
    }
  };

  // Keyboard: arrows step the day, or fine a slice of it (into view if it would leave it), Escape
  // lets go.
  const key = (e: KeyboardEvent) => {
    const { ctl, cursor, onCursor } = opts.current;
    if (e.key === "Escape" && cursor !== null) {
      onCursor(null);
      return;
    }
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const w = ctl.live();
    // Fine, a step is a 48th of the window: half an hour at a day.
    const by = fine() ? (w.b - w.a) / 48 : 1;
    const step = e.key === "ArrowLeft" ? -by : by;
    const next = Math.max(
      0,
      Math.min(
        ctl.n - by,
        (cursor ?? (fine() ? w.b - by : Math.ceil(w.b) - 1)) + (cursor === null ? 0 : step),
      ),
    );
    // Past an edge the window slides just far enough to hold the step (a day, or fine a slice).
    if (next < w.a) ctl.set({ a: next, b: next + (w.b - w.a) });
    else if (next >= w.b) ctl.set({ a: next + by - (w.b - w.a), b: next + by });
    onCursor(next);
  };

  el.addEventListener("keydown", key);
  el.addEventListener("pointerdown", down);
  el.addEventListener("pointermove", move);
  el.addEventListener("pointerup", up);
  el.addEventListener("pointercancel", up);
  el.addEventListener("wheel", wheel, { passive: false });
  return () => {
    clearTimeout(holdT);
    el.removeEventListener("keydown", key);
    el.removeEventListener("pointerdown", down);
    el.removeEventListener("pointermove", move);
    el.removeEventListener("pointerup", up);
    el.removeEventListener("pointercancel", up);
    el.removeEventListener("wheel", wheel);
  };
}

/** `bindGestures` as a ref-taking hook. */
export function useGestures(opts: GestureOptions) {
  const ref = useRef<HTMLDivElement>(null);
  const live = useRef(opts);
  live.current = opts;
  useEffect(() => {
    const el = ref.current;
    return el ? bindGestures(el, live) : undefined;
  }, []);
  return ref;
}

/** An element's width in CSS px, tracked, so an SVG can draw at 1:1 and its text never scales. */
export function useWidth<T extends Element>(fallback = 340) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([entry]) => {
      const w = entry?.contentRect.width;
      if (w && Math.abs(w - width) >= 1) setWidth(Math.round(w));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [width]);
  return [ref, width] as const;
}

/** Eases a y range toward its target, so zooming into a calm week stretches it instead of
 *  jumping; jumps under reduced motion or on first draw. */
export function useEasedRange(lo: number, hi: number): [number, number] {
  const [r, setR] = useState<[number, number]>([lo, hi]);
  const cur = useRef(r);
  useEffect(() => {
    if (reducedMotion()) {
      cur.current = [lo, hi];
      setR(cur.current);
      return;
    }
    let raf = 0;
    const step = () => {
      const [a, b] = cur.current;
      const na = a + (lo - a) * 0.25;
      const nb = b + (hi - b) * 0.25;
      const done = Math.abs(lo - na) + Math.abs(hi - nb) < (hi - lo) * 0.002;
      cur.current = done ? [lo, hi] : [na, nb];
      setR(cur.current);
      if (!done) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [lo, hi]);
  return r;
}
