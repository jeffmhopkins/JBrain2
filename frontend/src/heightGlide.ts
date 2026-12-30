// A box whose content swaps or folds glides between heights instead of jumping (owner,
// 2026-12-19: "when jumping between thinking/worked/complete in an agent turn, they need to
// smoothly change the chat position like our fade text effect does"). The chat follows its
// turns' sizes every frame (footFollow.ts), so a body that glides moves the chat by the pixel
// too; one that swaps in a frame moved it by the whole difference at once.

import { type RefObject, useLayoutEffect, useRef } from "react";
import { Glide } from "./footFollow";

export const GLIDE_MS = 320;
const EASE = "cubic-bezier(0.25, 0.7, 0.3, 1)";

/**
 * Glide `ref`'s height from what it last painted at to its new natural height whenever `key`
 * changes. Web Animations, not a CSS transition: the box keeps no inline height to clean up,
 * and a switch mid-glide starts from where the glide had got to.
 */
export function useHeightGlide(
  ref: RefObject<HTMLElement | null>,
  key: unknown,
  grow?: GrowOptions,
): void {
  const painted = useRef(0);
  const growth = useRef<GrowEase | null>(null);
  const growRef = useRef(grow);
  growRef.current = grow;
  const keyed = useRef(false);
  const glide = useRef<Animation | null>(null);
  const watched = useRef<{ el: HTMLElement; ro: ResizeObserver } | null>(null);
  // Every commit, not once: the box can mount after the hook's host (a turn whose panel appears
  // with its first reasoning), and a watcher armed only on the host's mount never saw it.
  useLayoutEffect(() => {
    const el = ref.current;
    if (watched.current?.el === el) return;
    watched.current?.ro.disconnect();
    watched.current = null;
    if (!el || typeof ResizeObserver === "undefined") return;
    painted.current = el.getBoundingClientRect().height;
    const ro = new ResizeObserver(() => {
      painted.current = el.getBoundingClientRect().height;
    });
    ro.observe(el);
    watched.current = { el, ro };
  });
  useLayoutEffect(
    () => () => {
      watched.current?.ro.disconnect();
      watched.current = null;
    },
    [],
  );
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` is the trigger; the DOM is read
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof el.animate !== "function") return;
    if (reducedMotion()) return;
    const known = growRef.current?.natural;
    // A box mounting has nothing to glide from.
    const first = !keyed.current;
    keyed.current = true;
    if (known) {
      if (first) return;
      // Its new height is read off its content, never off the box: reading the box laid the
      // chat out with it already shut, for that moment, and the chat's scroll clamped to that
      // shorter page and stayed there once the glide put the height back (a settling turn's
      // trace closing threw the view up by its whole height). Held mid-glide or mid-growth,
      // the box reads at what is painted; otherwise the observer has it.
      const from =
        glide.current || growth.current?.eased
          ? el.getBoundingClientRect().height
          : painted.current;
      const to = known(el);
      const prev = glide.current;
      if (Math.abs(to - from) >= 1) {
        glide.current = glideHeight(el, from, to, glide);
        prev?.cancel();
      } else {
        prev?.cancel();
        glide.current = null;
      }
      growth.current?.release();
      return;
    }
    // The switch glides on its own from what is painted, to the height the box takes whole.
    const from0 = el.getBoundingClientRect().height;
    const held = growth.current?.eased === true;
    growth.current?.release();
    // Mid-glide the box reads at its animated height; settled, at its new one, so the start
    // is the height the observer last saw painted.
    const from = glide.current || held ? from0 : painted.current;
    glide.current?.cancel();
    glide.current = null;
    const to = el.getBoundingClientRect().height;
    if (Math.abs(to - from) < 1) return;
    glide.current = glideHeight(el, from, to, glide);
  }, [key]);
  // After the switch's own glide is set: the growth ease stands aside while that runs.
  useLayoutEffect(() => {
    const el = ref.current;
    const g = growRef.current;
    if (!el || !g?.live || typeof requestAnimationFrame === "undefined" || reducedMotion()) {
      growth.current?.release();
      growth.current = null;
      return;
    }
    if (growth.current?.el !== el) {
      growth.current?.release();
      growth.current = new GrowEase(el, (box) => growRef.current?.natural(box) ?? 0);
    }
    growth.current.sync(glide.current !== null);
  });
  // Growth that is no commit of this box's own (a trace line its parent added) is seen as
  // its content resizes, still before the frame paints. Re-armed when the view switches or
  // the turn goes live, not on every delta.
  // biome-ignore lint/correctness/useExhaustiveDependencies: what it watches changes with these
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => growth.current?.sync(glide.current !== null));
    for (const c of growRef.current?.content?.(el) ?? []) ro.observe(c);
    return () => ro.disconnect();
  }, [key, grow?.live]);
  useLayoutEffect(
    () => () => {
      growth.current?.release();
      growth.current = null;
    },
    [],
  );
}

/** Start `el`'s glide from `from` to `to`; it takes effect at once, so the box never lays out
 *  at its new height first. */
function glideHeight(
  el: HTMLElement,
  from: number,
  to: number,
  slot: { current: Animation | null },
): Animation {
  // A grid body folds its one row to 0fr as it closes, which would squash its content to
  // nothing at once; held at 1fr, what was showing stays as the box glides shut over it.
  const a = el.animate(
    [
      { height: `${from}px`, gridTemplateRows: "1fr" },
      { height: `${to}px`, gridTemplateRows: "1fr" },
    ],
    { duration: GLIDE_MS, easing: EASE },
  );
  a.onfinish = () => {
    if (slot.current === a) slot.current = null;
  };
  return a;
}

function reducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

export interface GrowOptions {
  /** Whether growth eases now: while its turn streams. */
  live: boolean;
  /** The box's height with nothing holding it: what its content asks for. */
  natural: (el: HTMLElement) => number;
  /** What to watch for growth no commit of the box's own makes. */
  content?: (el: HTMLElement) => Iterable<Element>;
}

// Time constant of the growth ease: a line landing every few tenths of a second reads as one
// rise rather than a step per line.
const GROW_TAU_MS = 90;

const easing = new Set<GrowEase>();
let raf: number | null = null;
let steppedAt = Number.NaN;

/** Whether some box is easing its growth: a follow holding the chat on its foot keeps to it by
 *  the pixel while one is (`FootFollower`'s `grows`). */
export function growthEasing(): boolean {
  return easing.size > 0;
}

/** One frame of every growth ease, once a frame whoever asks first: the chat's follow steps
 *  them before it reads the chat's height, so the two never land a frame apart. */
export function stepGrowth(now: number): void {
  if (now === steppedAt) return;
  steppedAt = now;
  for (const g of [...easing]) g.step(now);
}

function frame(now: number): void {
  raf = null;
  stepGrowth(now);
  if (easing.size > 0) raf = requestAnimationFrame(frame);
}

/**
 * A box whose content grows while its turn streams (a reasoning line wrapping, a step landing)
 * eases to its new height instead of taking it in the frame: under it sit the helpers' lanes,
 * and every jump pushed them down a line, to ease back up as the chat followed its foot (owner
 * 2026-12-29: "it gets super jumpy"). The box holds the height it painted, clipped, and grows
 * from there by the pixel.
 */
class GrowEase {
  private readonly glide = new Glide();
  private seen: number | null = null;
  private last = 0;

  constructor(
    readonly el: HTMLElement,
    private readonly natural: (el: HTMLElement) => number,
  ) {}

  get eased(): boolean {
    return this.glide.value !== null;
  }

  /** Before a frame paints: hold what was painted, and ease on from there. */
  sync(gliding: boolean): void {
    const n = this.natural(this.el);
    if (gliding) {
      // The switch's own glide has the box: start from where it lands.
      this.release();
      this.seen = n;
      return;
    }
    if (this.glide.value === null) {
      if (this.seen === null || Math.abs(n - this.seen) < 0.5) {
        this.seen = n;
        return;
      }
      this.glide.set(this.seen);
      this.last = 0;
    }
    this.seen = n;
    this.write();
    easing.add(this);
    if (raf === null) raf = requestAnimationFrame(frame);
  }

  step(now: number): void {
    if (!this.el.isConnected) {
      this.release();
      return;
    }
    const n = this.natural(this.el);
    this.seen = n;
    const dt = this.last ? Math.min(64, Math.max(1, now - this.last)) : 16;
    this.last = now;
    const x = this.glide.step(n, dt, GROW_TAU_MS);
    if (x === n && !this.glide.moving) this.release();
    else this.write();
  }

  private write(): void {
    const x = this.glide.value;
    if (x !== null) this.el.style.height = `${Math.round(x * 100) / 100}px`;
  }

  /** Let the box take its own height again. */
  release(): void {
    easing.delete(this);
    if (this.glide.value !== null) this.el.style.removeProperty("height");
    this.glide.set(null);
    this.last = 0;
  }
}
