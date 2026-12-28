// The floating buttons (the chat's tucked timer bell, the cast button) can be dragged to
// another spot and snap into it when let go (owner, 2026-12-26). There are six spots: either
// side, at the top (where the button sits by CSS), the middle, or the bottom just above the
// omnibox. The spot is kept per button across reloads. While a button is held, a delete target
// shows at the bottom middle; letting go on it does the button's delete (stop every cast,
// cancel the chat's timers).

import {
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { TrashIcon } from "./icons";

export type Side = "left" | "right";
export type Row = "top" | "middle" | "bottom";
export interface Spot {
  side: Side;
  row: Row;
}
export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** How far a press must travel before it is a drag and not a tap. */
const DRAG_PX = 8;
/** How long after a drag ends its click is still the drag's. */
const SWALLOW_MS = 400;
/** The snap's glide into its spot. */
const SNAP_MS = 180;
/** The spot the CSS already puts a button in: kept as no spot, so CSS rules (the cast
 *  button stepping under the bell) still apply there. */
const HOME: Spot = { side: "right", row: "top" };
const SPOTS: Spot[] = (["right", "left"] as const).flatMap((side) =>
  (["top", "middle", "bottom"] as const).map((row) => ({ side, row })),
);

export function readSpot(key: string): Spot | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const v = JSON.parse(raw) as Partial<Spot>;
    const side = v.side === "left" || v.side === "right" ? v.side : null;
    const row = v.row === "top" || v.row === "middle" || v.row === "bottom" ? v.row : null;
    return side && row ? { side, row } : null;
  } catch {
    return null;
  }
}

function writeSpot(key: string, spot: Spot | null): void {
  try {
    if (spot === null || isHome(spot)) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(spot));
  } catch {
    // Private mode or a full store: the spot holds until the page reloads.
  }
}

function isHome(s: Spot): boolean {
  return s.side === HOME.side && s.row === HOME.row;
}

/** A spot's top-left corner, in viewport px, for a button `w` × `h` inside `area`. */
export function spotCorner(spot: Spot, area: Box, w: number, h: number): { x: number; y: number } {
  const x = spot.side === "left" ? area.left : area.right - w;
  const low = Math.max(area.top, area.bottom - h);
  const y = spot.row === "top" ? area.top : spot.row === "bottom" ? low : (area.top + low) / 2;
  return { x, y };
}

function overlaps(a: Box, b: Box): boolean {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

/** The spot whose center is nearest (cx, cy), passing over any another button already holds.
 *  Home is never passed over: CSS keeps the buttons apart there. */
export function nearestSpot(
  cx: number,
  cy: number,
  area: Box,
  w: number,
  h: number,
  taken: readonly Box[],
  homeAlwaysFree = true,
): Spot {
  const ranked = SPOTS.map((s) => {
    const { x, y } = spotCorner(s, area, w, h);
    const d = (x + w / 2 - cx) ** 2 + (y + h / 2 - cy) ** 2;
    const box = { left: x, top: y, right: x + w, bottom: y + h };
    return { s, d, free: (homeAlwaysFree && isHome(s)) || !taken.some((t) => overlaps(t, box)) };
  }).sort((a, b) => a.d - b.d);
  return (ranked.find((r) => r.free) ?? ranked[0])?.s ?? HOME;
}

/** Where the button may sit: its CSS spot sets the top and the side inset; the bottom is the
 *  omnibox's top (or the screen's foot), less the same inset. Measured with the button put
 *  back where CSS has it, so the area never drifts with a spot already applied. */
function measure(el: HTMLElement): { area: Box; origin: { x: number; y: number } } {
  const s = el.style;
  const kept = { top: s.top, left: s.left, right: s.right, bottom: s.bottom };
  s.top = s.left = s.right = s.bottom = "";
  const parent = el.offsetParent as HTMLElement | null;
  const fixed = getComputedStyle(el).position === "fixed" || parent === null;
  const pr = fixed
    ? { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight }
    : parent.getBoundingClientRect();
  const origin = fixed
    ? { x: 0, y: 0 }
    : { x: pr.left + parent.clientLeft, y: pr.top + parent.clientTop };
  const top = origin.y + el.offsetTop;
  const right = origin.x + el.offsetLeft + el.offsetWidth;
  Object.assign(s, kept);
  const inset = Math.max(0, pr.right - right);
  let floor = Math.min(pr.bottom, window.innerHeight);
  for (const d of document.querySelectorAll<HTMLElement>(".dock .omnibox")) {
    const r = d.getBoundingClientRect();
    if (r.height > 0 && r.top < floor && r.top > top) floor = r.top;
  }
  return {
    area: { left: pr.left + inset, top, right, bottom: Math.max(top, floor - inset) },
    origin,
  };
}

function place(el: HTMLElement, spot: Spot | null): void {
  const s = el.style;
  // Inside a hidden screen (display: none) there is nothing to measure; the observer places it
  // again when it shows.
  if (el.getClientRects().length === 0) return;
  if (spot === null) {
    s.top = s.left = s.right = s.bottom = "";
    return;
  }
  const { area, origin } = measure(el);
  const w = el.offsetWidth;
  const h = el.offsetHeight;
  let { x, y } = spotCorner(spot, area, w, h);
  // A spot kept while the other button wasn't up may be the one it holds now: take the nearest
  // free one instead, for now, without forgetting the kept spot.
  const mine = { left: x, top: y, right: x + w, bottom: y + h };
  const taken = othersBoxes(el);
  if (taken.some((t) => overlaps(t, mine))) {
    // Home is checked too: this button is marked moved, so CSS won't keep the two apart there.
    ({ x, y } = spotCorner(
      nearestSpot(x + w / 2, y + h / 2, area, w, h, taken, false),
      area,
      w,
      h,
    ));
  }
  s.top = `${y - origin.y}px`;
  s.left = `${x - origin.x}px`;
  s.right = "auto";
  s.bottom = "auto";
}

function othersBoxes(el: HTMLElement): DOMRect[] {
  return [...document.querySelectorAll<HTMLElement>("[data-snap-float]")]
    .filter((o) => o !== el && o.getClientRects().length > 0)
    .map((o) => o.getBoundingClientRect());
}

function reducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

interface Options {
  /** Where this button's spot is kept. */
  storageKey: string;
  /** The button is on screen (its ref holds it); the spot is applied when it turns true. */
  shown: boolean;
  /** What the delete target says while this button is held over it. */
  deleteLabel: string;
  onDelete: () => void;
}

/** Makes `ref`'s button draggable between the spots. Spread `bind` on the button and render
 *  `tray` beside it. A drag swallows the click that follows it, so a drag never also taps. */
export function useSnapFloat(
  ref: RefObject<HTMLElement | null>,
  { storageKey, shown, deleteLabel, onDelete }: Options,
): {
  bind: {
    onPointerDown: (e: PointerEvent<HTMLElement>) => void;
    onPointerMove: (e: PointerEvent<HTMLElement>) => void;
    onPointerUp: (e: PointerEvent<HTMLElement>) => void;
    onPointerCancel: (e: PointerEvent<HTMLElement>) => void;
    onClickCapture: (e: { preventDefault(): void; stopPropagation(): void }) => void;
    style: CSSProperties;
    "data-snap-float": string;
    "data-snap-side": Side;
    "data-snap-moved": "" | undefined;
  };
  tray: ReactNode;
} {
  const [spot, setSpot] = useState<Spot | null>(() => readSpot(storageKey));
  const [dragging, setDragging] = useState(false);
  const [overTrash, setOverTrash] = useState(false);
  const press = useRef<{ id: number; x: number; y: number; moved: boolean } | null>(null);
  /** Until when a click is the tail of a drag: a touch's tap slop is wider than DRAG_PX, so
   *  the browser can still send its tap after a short drag, as a separate task. */
  const swallowUntil = useRef(0);
  const trashRef = useRef<HTMLDivElement | null>(null);
  const deleteRef = useRef(onDelete);
  deleteRef.current = onDelete;

  useLayoutEffect(() => {
    const el = ref.current;
    if (!shown || !el) return;
    place(el, spot);
    const again = () => {
      if (!press.current?.moved) place(el, spot);
    };
    window.addEventListener("resize", again);
    // The omnibox grows with what is typed in it; a bottom spot rides up with it.
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(again) : null;
    for (const d of document.querySelectorAll(".dock .omnibox")) ro?.observe(d);
    // Fires when its screen is shown again after being hidden, so it is placed once visible.
    ro?.observe(el);
    return () => {
      window.removeEventListener("resize", again);
      ro?.disconnect();
    };
  }, [ref, shown, spot]);

  const end = useCallback(() => {
    press.current = null;
    setDragging(false);
    setOverTrash(false);
  }, []);

  // A button that goes away while held (the last cast ended, the timers went off) never sees
  // its release: drop the drag so the target isn't already up when it next shows.
  useEffect(() => {
    if (!shown) end();
  }, [shown, end]);

  const overTrashAt = (x: number, y: number) => {
    const r = trashRef.current?.getBoundingClientRect();
    return !!r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
  };

  const onPointerDown = (e: PointerEvent<HTMLElement>) => {
    if (e.button !== 0 || e.isPrimary === false) return;
    swallowUntil.current = 0;
    press.current = { id: e.pointerId, x: e.clientX, y: e.clientY, moved: false };
    // A mouse leaves a 46 px button before it has gone far enough to be a drag; held from the
    // press, its moves still come here (a finger's do anyway).
    try {
      e.currentTarget.setPointerCapture?.(e.pointerId);
    } catch {
      // A pointer already gone: the release that follows is never seen, and nothing moves.
    }
  };
  const onPointerMove = (e: PointerEvent<HTMLElement>) => {
    const p = press.current;
    const el = ref.current;
    if (!p || p.id !== e.pointerId || !el) return;
    const dx = e.clientX - p.x;
    const dy = e.clientY - p.y;
    if (!p.moved) {
      if (Math.hypot(dx, dy) < DRAG_PX) return;
      p.moved = true;
      el.style.transition = "none";
      setDragging(true);
    }
    el.style.transform = `translate(${dx}px, ${dy}px)`;
    setOverTrash(overTrashAt(e.clientX, e.clientY));
  };
  const onPointerUp = (e: PointerEvent<HTMLElement>) => {
    const p = press.current;
    const el = ref.current;
    if (!p || p.id !== e.pointerId || !el) return;
    if (!p.moved) {
      press.current = null;
      return;
    }
    // The click this release is about to fire belongs to the drag.
    swallowUntil.current = Date.now() + SWALLOW_MS;
    const dropped = overTrashAt(e.clientX, e.clientY);
    const was = el.getBoundingClientRect();
    end();
    if (dropped) {
      el.style.transform = "";
      el.style.transition = "";
      deleteRef.current();
      return;
    }
    const { area } = measure(el);
    const taken = othersBoxes(el);
    const next = nearestSpot(
      was.left + was.width / 2,
      was.top + was.height / 2,
      area,
      el.offsetWidth,
      el.offsetHeight,
      taken,
    );
    const kept = isHome(next) ? null : next;
    el.style.transform = "";
    place(el, kept);
    writeSpot(storageKey, kept);
    setSpot(kept);
    // Glide from where the finger let go into the spot rather than jumping there.
    if (!reducedMotion()) {
      const now = el.getBoundingClientRect();
      el.style.transform = `translate(${was.left - now.left}px, ${was.top - now.top}px)`;
      void el.offsetWidth;
      el.style.transition = `transform ${SNAP_MS}ms ease-out`;
      el.style.transform = "";
      window.setTimeout(() => {
        el.style.transition = "";
      }, SNAP_MS);
    } else {
      el.style.transition = "";
    }
  };
  const onPointerCancel = (e: PointerEvent<HTMLElement>) => {
    const el = ref.current;
    if (!press.current || press.current.id !== e.pointerId) return;
    if (el) {
      el.style.transform = "";
      el.style.transition = "";
    }
    end();
  };
  const onClickCapture = (e: { preventDefault(): void; stopPropagation(): void }) => {
    if (Date.now() > swallowUntil.current) return;
    swallowUntil.current = 0;
    e.preventDefault();
    e.stopPropagation();
  };

  // A drag the page lost track of (the app sent to the background mid-drag) puts the button back.
  useEffect(() => {
    if (!dragging) return;
    const lost = () => {
      if (document.visibilityState === "visible") return;
      const el = ref.current;
      if (el) {
        el.style.transform = "";
        el.style.transition = "";
      }
      end();
    };
    document.addEventListener("visibilitychange", lost);
    return () => document.removeEventListener("visibilitychange", lost);
  }, [dragging, end, ref]);

  const tray = dragging
    ? createPortal(
        <div
          ref={trashRef}
          className={`snap-trash${overTrash ? " over" : ""}`}
          style={{ bottom: trashBottom() }}
          aria-hidden="true"
        >
          <TrashIcon size={20} />
          <span>{overTrash ? deleteLabel : "Drop here to delete"}</span>
        </div>,
        document.body,
      )
    : null;

  return {
    bind: {
      onPointerDown,
      onPointerMove,
      onPointerUp,
      onPointerCancel,
      onClickCapture,
      style: dragging ? { zIndex: 90, touchAction: "none" } : { touchAction: "none" },
      "data-snap-float": "",
      "data-snap-side": spot?.side ?? HOME.side,
      // Off its CSS spot: the cast button no longer steps down to make room for the bell.
      "data-snap-moved": spot ? "" : undefined,
    },
    tray,
  };
}

/** The delete target sits just above the omnibox, or near the screen's foot without one. */
function trashBottom(): string {
  let floor = window.innerHeight;
  for (const d of document.querySelectorAll<HTMLElement>(".dock .omnibox")) {
    const r = d.getBoundingClientRect();
    if (r.height > 0 && r.top < floor) floor = r.top;
  }
  const lift = window.innerHeight - floor;
  return lift > 0 ? `${lift + 44}px` : "calc(24px + env(safe-area-inset-bottom, 0px))";
}
