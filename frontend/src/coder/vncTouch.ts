// Touch control of the Coder desktop on a phone (the viewer frame, coder-vnc.html). noVNC's
// own touch handling maps a finger straight to the pointer and a pinch to the sandbox's
// Ctrl+scroll, which on a half-height pane leaves a 10-pixel target under a thumb. This takes
// the touches instead: pinch zooms the view here, and one finger either steers the pointer
// like a laptop trackpad (the default) or clicks where it lands ("tap"). Pure state over an
// injected surface, so the gestures are tested without a canvas.

import { MAX_ZOOM, type PointerMode } from "./vncMessages";

export interface Pt {
  id: number;
  x: number;
  y: number;
}

/** Sizes in the frame's CSS pixels with no zoom applied; fb is the desktop's own pixels. */
export interface DeskLayout {
  boxW: number;
  boxH: number;
  canvasX: number;
  canvasY: number;
  canvasW: number;
  canvasH: number;
  fbW: number;
  fbH: number;
}

export type MouseKind = "mousedown" | "mouseup" | "mousemove";

export interface DeskSurface {
  layout(): DeskLayout | null;
  setView(zoom: number, tx: number, ty: number): void;
  /** x, y in desktop pixels; buttons is the DOM mask held after this event. */
  mouse(kind: MouseKind, x: number, y: number, buttons: number, button: number): void;
  /** buttons: what is held, so a scroll under Hold · drag does not let go of it. */
  wheel(x: number, y: number, dy: number, buttons: number): void;
  /** Where the drawn pointer sits on screen, or null to hide it. */
  pointer(at: { x: number; y: number } | null): void;
  zoomed(level: number): void;
  now(): number;
  after(ms: number, fn: () => void): () => void;
}

const TAP_SLOP = 10;
const TAP_MS = 300;
const LONG_PRESS_MS = 550;
// A two-finger gesture is a pinch once the spread changes by this much, a scroll once the
// fingers travel together this far, whichever comes first.
const PINCH_RATIO = 0.12;
const SCROLL_SLOP = 14;
// Keep the steered pointer this far inside the pane's edge when zoomed.
const FOLLOW_MARGIN = 28;
const LEFT = 1;
const RIGHT = 2;

type Gesture =
  | { kind: "none" }
  | {
      kind: "one";
      id: number;
      start: Pt;
      last: Pt;
      lastT: number;
      t0: number;
      moved: boolean;
      dragging: boolean;
      cancelLong: (() => void) | null;
    }
  | {
      kind: "two";
      t0: number;
      d0: number;
      c0: { x: number; y: number };
      lastC: { x: number; y: number };
      z0: number;
      tx0: number;
      ty0: number;
      as: "undecided" | "pinch" | "scroll";
    }
  // Fingers left over after a two-finger gesture do nothing until all are up.
  | { kind: "spent" };

function dist(a: Pt, b: Pt): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

export class TouchDesk {
  private mode: PointerMode = "trackpad";
  private control = false;
  private zoom = 1;
  private tx = 0;
  private ty = 0;
  private px = 0;
  private py = 0;
  private placed = false;
  private held = 0;
  private fb = "";
  private g: Gesture = { kind: "none" };

  constructor(private readonly s: DeskSurface) {}

  setControl(on: boolean): void {
    if (!on) this.release();
    this.control = on;
    this.showPointer();
  }

  setMode(mode: PointerMode): void {
    this.cancelGesture();
    this.mode = mode;
  }

  fit(): void {
    this.setZoom(1, 0, 0);
  }

  /** The strip's Left / Right: a click where the pointer is. */
  click(which: "left" | "right"): void {
    if (!this.control || this.ensurePointer() === null) return;
    const bit = which === "left" ? LEFT : RIGHT;
    const btn = which === "left" ? 0 : 2;
    this.s.mouse("mousedown", this.px, this.py, this.held | bit, btn);
    this.s.mouse("mouseup", this.px, this.py, this.held, btn);
    this.showPointer();
  }

  /** Hold · drag: the left button stays down while the pointer moves, until let go. */
  hold(on: boolean): void {
    if (!this.control || this.ensurePointer() === null) return;
    this.showPointer();
    if (on && !(this.held & LEFT)) {
      this.held |= LEFT;
      this.s.mouse("mousedown", this.px, this.py, this.held, 0);
    } else if (!on && this.held & LEFT) {
      this.held &= ~LEFT;
      this.s.mouse("mouseup", this.px, this.py, this.held, 0);
    }
  }

  /** The minimap's tap or drag: put this spot (frame pixels, unzoomed) in the middle. */
  centerOn(x: number, y: number): void {
    const l = this.s.layout();
    if (l === null) return;
    this.setZoom(this.zoom, l.boxW / 2 - x * this.zoom, l.boxH / 2 - y * this.zoom);
  }

  /** The view now, for the minimap's box: zoom and offset in frame pixels. */
  view(): { zoom: number; tx: number; ty: number } {
    return { zoom: this.zoom, tx: this.tx, ty: this.ty };
  }

  /** The pane changed size (the strip came or went, a keyboard opened): keep the zoom and
   * re-clamp it; only a desktop of a new size starts over at fit. */
  resized(): void {
    const l = this.s.layout();
    const fb = l === null ? "" : `${l.fbW}x${l.fbH}`;
    if (fb !== this.fb) {
      this.fb = fb;
      this.fit();
      return;
    }
    this.setZoom(this.zoom, this.tx, this.ty);
  }

  down(active: Pt[]): void {
    if (this.g.kind === "spent") return;
    if (active.length >= 2) {
      const [a, b] = active as [Pt, Pt];
      if (this.g.kind === "one") this.endOne(false);
      const c = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      this.g = {
        kind: "two",
        t0: this.s.now(),
        d0: Math.max(1, dist(a, b)),
        c0: c,
        lastC: c,
        z0: this.zoom,
        tx0: this.tx,
        ty0: this.ty,
        as: "undecided",
      };
      return;
    }
    const p = active[0];
    if (p === undefined || this.g.kind !== "none") return;
    const t = this.s.now();
    this.g = {
      kind: "one",
      id: p.id,
      start: p,
      last: p,
      lastT: t,
      t0: t,
      moved: false,
      dragging: false,
      cancelLong: null,
    };
    if (this.mode === "tap" && this.control) {
      const g = this.g;
      g.cancelLong = this.s.after(LONG_PRESS_MS, () => {
        g.cancelLong = null;
        if (this.g !== g || g.moved) return;
        this.placeAt(g.start);
        this.click("right");
        this.g = { kind: "spent" };
      });
    }
  }

  move(active: Pt[]): void {
    const g = this.g;
    if (g.kind === "two") {
      const [a, b] = active as [Pt | undefined, Pt | undefined];
      if (a === undefined || b === undefined) return;
      this.moveTwo(g, a, b);
      return;
    }
    if (g.kind !== "one") return;
    const p = active.find((q) => q.id === g.id);
    if (p === undefined) return;
    const t = this.s.now();
    if (!g.moved && dist(p, g.start) > TAP_SLOP) {
      g.moved = true;
      g.cancelLong?.();
      g.cancelLong = null;
      if (this.mode === "tap" && this.control) {
        this.placeAt(g.start);
        g.dragging = true;
        this.s.mouse("mousemove", this.px, this.py, this.held, 0);
        this.s.mouse("mousedown", this.px, this.py, this.held | LEFT, 0);
      }
    }
    if (g.moved && !this.control) {
      // Only watching: there is no pointer to steer, so the finger moves the zoomed view.
      this.setZoom(this.zoom, this.tx + p.x - g.last.x, this.ty + p.y - g.last.y);
    } else if (g.moved) {
      if (this.mode === "tap") {
        if (this.control) {
          this.placeAt(p);
          this.s.mouse("mousemove", this.px, this.py, this.held | (g.dragging ? LEFT : 0), 0);
        }
      } else {
        this.steer(p.x - g.last.x, p.y - g.last.y, Math.max(1, t - g.lastT));
      }
    }
    g.last = p;
    g.lastT = t;
  }

  /** canceled: the system took the touches (a notification, a gesture): never a click. */
  up(active: Pt[], canceled = false): void {
    const g = this.g;
    if (g.kind === "one") {
      if (!active.some((q) => q.id === g.id)) this.endOne(!canceled);
      if (active.length === 0) this.g = { kind: "none" };
      return;
    }
    if (g.kind === "two") {
      if (!canceled && g.as === "undecided" && this.s.now() - g.t0 < TAP_MS && this.control) {
        // Two-finger tap: a right click, at the pointer or, in tap mode, between the fingers.
        if (this.mode === "tap") this.placeAt(g.c0);
        this.click("right");
      }
      this.g = active.length === 0 ? { kind: "none" } : { kind: "spent" };
      return;
    }
    if (active.length === 0) this.g = { kind: "none" };
  }

  private endOne(lifted: boolean): void {
    const g = this.g;
    if (g.kind !== "one") return;
    g.cancelLong?.();
    this.g = lifted ? { kind: "none" } : { kind: "spent" };
    if (!this.control) return;
    if (g.dragging) {
      this.s.mouse("mouseup", this.px, this.py, this.held, 0);
      return;
    }
    const quick = this.s.now() - g.t0 < TAP_MS;
    if (!lifted || g.moved || !quick) return;
    if (this.mode === "tap") this.placeAt(g.start);
    // Under Hold the button is already down; a tap there would let it go behind the owner.
    if (!(this.held & LEFT)) this.click("left");
  }

  private moveTwo(g: Extract<Gesture, { kind: "two" }>, a: Pt, b: Pt): void {
    const c = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    const ratio = dist(a, b) / g.d0;
    if (g.as === "undecided") {
      if (Math.abs(ratio - 1) > PINCH_RATIO) g.as = "pinch";
      else if (Math.hypot(c.x - g.c0.x, c.y - g.c0.y) > SCROLL_SLOP) g.as = "scroll";
    }
    if (g.as === "pinch") {
      const z = clamp(g.z0 * ratio, 1, MAX_ZOOM);
      // Keep the spot first pinched under the fingers' midpoint as they move.
      const ux = (g.c0.x - g.tx0) / g.z0;
      const uy = (g.c0.y - g.ty0) / g.z0;
      this.setZoom(z, c.x - ux * z, c.y - uy * z);
    } else if (g.as === "scroll" && this.control) {
      this.ensurePointer();
      // Natural scrolling: the page follows the fingers, as on a laptop trackpad.
      this.s.wheel(this.px, this.py, (g.lastC.y - c.y) * 2, this.held);
    }
    g.lastC = c;
  }

  private steer(dx: number, dy: number, dt: number): void {
    const l = this.ensurePointer();
    if (l === null) return;
    // A slow finger moves the pointer less than it travels, a fast one more: land on a few
    // pixels without crossing the desktop in ten swipes.
    const speed = Math.hypot(dx, dy) / dt;
    const gain = clamp(0.45 + speed * 1.4, 0.45, 2.4);
    const perPx = l.fbW / l.canvasW / this.zoom;
    this.px = clamp(this.px + dx * gain * perPx, 0, l.fbW - 1);
    this.py = clamp(this.py + dy * gain * perPx, 0, l.fbH - 1);
    if (this.control) this.s.mouse("mousemove", this.px, this.py, this.held, 0);
    this.follow(l);
    this.showPointer();
  }

  private follow(l: DeskLayout): void {
    if (this.zoom <= 1) return;
    const v = this.visOf(l, this.px, this.py);
    let { tx, ty } = this;
    if (v.x < FOLLOW_MARGIN) tx += FOLLOW_MARGIN - v.x;
    if (v.x > l.boxW - FOLLOW_MARGIN) tx -= v.x - (l.boxW - FOLLOW_MARGIN);
    if (v.y < FOLLOW_MARGIN) ty += FOLLOW_MARGIN - v.y;
    if (v.y > l.boxH - FOLLOW_MARGIN) ty -= v.y - (l.boxH - FOLLOW_MARGIN);
    this.setZoom(this.zoom, tx, ty);
  }

  private setZoom(z: number, tx: number, ty: number): void {
    const l = this.s.layout();
    const box = l ?? { boxW: 0, boxH: 0 };
    if (l !== null) this.fb = `${l.fbW}x${l.fbH}`;
    // A level that reads 1.0 is fit: the tab hides its Fit chip, so the view must match.
    this.zoom = Math.round(z * 10) / 10 <= 1 ? 1 : z;
    this.tx = clamp(tx, box.boxW - box.boxW * this.zoom, 0);
    this.ty = clamp(ty, box.boxH - box.boxH * this.zoom, 0);
    this.s.setView(this.zoom, this.tx, this.ty);
    this.s.zoomed(Math.round(this.zoom * 10) / 10);
    this.showPointer();
  }

  private visOf(l: DeskLayout, x: number, y: number) {
    const s = l.canvasW / l.fbW;
    return {
      x: this.tx + this.zoom * (l.canvasX + x * s),
      y: this.ty + this.zoom * (l.canvasY + y * s),
    };
  }

  private placeAt(p: { x: number; y: number }): void {
    const l = this.s.layout();
    if (l === null) return;
    const s = l.canvasW / l.fbW;
    this.px = clamp(((p.x - this.tx) / this.zoom - l.canvasX) / s, 0, l.fbW - 1);
    this.py = clamp(((p.y - this.ty) / this.zoom - l.canvasY) / s, 0, l.fbH - 1);
    this.placed = true;
    this.showPointer();
  }

  /** The pointer starts in the desktop's middle the first time it is needed. */
  private ensurePointer(): DeskLayout | null {
    const l = this.s.layout();
    if (l === null || l.fbW === 0) return null;
    if (!this.placed) {
      this.px = l.fbW / 2;
      this.py = l.fbH / 2;
      this.placed = true;
    }
    return l;
  }

  private showPointer(): void {
    const l = this.s.layout();
    if (!this.control || !this.placed || l === null || l.fbW === 0) {
      this.s.pointer(null);
      return;
    }
    this.s.pointer(this.visOf(l, this.px, this.py));
  }

  private release(): void {
    this.cancelGesture();
    if (this.held && this.control) this.s.mouse("mouseup", this.px, this.py, 0, 0);
    this.held = 0;
  }

  private cancelGesture(): void {
    const g = this.g;
    if (g.kind === "one") {
      g.cancelLong?.();
      if (g.dragging && this.control) this.s.mouse("mouseup", this.px, this.py, this.held, 0);
    }
    this.g = { kind: "none" };
  }
}
