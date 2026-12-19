// How a box follows text streaming into it: by the pixel, not by the line (owner's pick C of
// `docs/mocks/stream-scroll/`, 2026-12-19: "at like 80+tok/s vertical line pushes is choppy").
// Snapping to the foot on every delta moved the view a whole line in one frame each time the
// newest line wrapped. Instead the view rises by how far the newest line is written: as words
// fill a line it climbs that fraction of a line height, so a line rises one line-height over the
// time it takes to write and a wrap adds nothing. The streaming text keeps one line of runway
// under it (`[data-stream-live]` / `[data-stream-runway]` in styles.css) so the newest line is always in view, and what
// is left (a paragraph break, a card landing) is eased out over a few frames, never jumped.

import { type RefObject, useLayoutEffect, useRef } from "react";

// Time constant of the ease toward the target: short, so the view stays on the writing. More
// than a line behind (a paragraph break, a card landing) closes faster, so it is never cut off.
const EASE_MS = 70;
const CATCH_UP_MS = 50;
const CATCH_UP_PX = 24;

function reducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

/** Where the newest line of `el`'s text ends across its line, 0 (just wrapped) to 1 (full). */
export function lineFill(el: HTMLElement): number {
  // `display: contents` has no box of its own: measure against the box it flows in.
  let host: HTMLElement = el;
  while (host.getBoundingClientRect().width === 0 && host.parentElement) host = host.parentElement;
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let node = walk.lastChild() as Text | null;
  while (node && node.data.trimEnd() === "") node = walk.previousNode() as Text | null;
  if (!node) return 1;
  const end = node.data.trimEnd().length;
  const r = document.createRange();
  r.setStart(node, end - 1);
  r.setEnd(node, end);
  const rects = r.getClientRects();
  const last = rects[rects.length - 1];
  const box = host.getBoundingClientRect();
  if (!last || box.width === 0) return 1;
  const style = getComputedStyle(host);
  const left = box.left + (Number.parseFloat(style.paddingLeft) || 0);
  const width =
    box.width -
    (Number.parseFloat(style.paddingLeft) || 0) -
    (Number.parseFloat(style.paddingRight) || 0);
  return Math.max(0, Math.min(1, (last.right - left) / Math.max(1, width)));
}

function lineHeight(el: HTMLElement): number {
  let host: HTMLElement = el;
  while (host.getBoundingClientRect().width === 0 && host.parentElement) host = host.parentElement;
  const s = getComputedStyle(host);
  const lh = Number.parseFloat(s.lineHeight);
  return Number.isFinite(lh) ? lh : (Number.parseFloat(s.fontSize) || 16) * 1.2;
}

/** Where the box should sit: its foot, less the part of the runway line not yet written. */
export function followTarget(foot: number, fill: number, lh: number): number {
  return Math.max(0, foot - lh + fill * lh);
}

/**
 * Follows the foot of a scrolling box. `request()` after anything that may have grown it; the
 * follower eases there over the next frames and stops once it arrives. `live()` names the text
 * streaming at the box's end, if any: while it does, the box follows that text by the pixel.
 * `onMove` sees each position the follower writes, so a host can tell its own scrolls apart
 * from the reader's.
 */
export class FootFollower {
  private raf: number | null = null;
  private pos: number | null = null;
  private last = 0;

  constructor(
    readonly box: HTMLElement,
    private readonly live: () => HTMLElement | null,
    private readonly onMove?: (top: number) => void,
  ) {}

  private target(): number {
    const b = this.box;
    const foot = Math.max(0, b.scrollHeight - b.clientHeight);
    const text = this.live();
    if (!text) return foot;
    return Math.min(foot, followTarget(foot, lineFill(text), lineHeight(text)));
  }

  private write(top: number): void {
    this.box.scrollTop = top;
    this.onMove?.(this.box.scrollTop);
  }

  /** Jump to the target now: a chat just opened, nothing is streaming, or motion is reduced.
   *  With no streaming text the target is the foot, written as the full height so the browser
   *  clamps it (the box may grow before it lays out). */
  snap(): void {
    this.cancel();
    const text = this.live();
    this.pos = text ? this.target() : null;
    this.write(text ? this.target() : this.box.scrollHeight);
  }

  request(): void {
    // Only streaming text is followed by the pixel; anything else lands as it always has.
    if (reducedMotion() || typeof requestAnimationFrame === "undefined" || !this.live()) {
      this.snap();
      return;
    }
    if (this.raf !== null) return;
    this.last = 0;
    this.raf = requestAnimationFrame(this.tick);
  }

  cancel(): void {
    if (this.raf !== null) cancelAnimationFrame(this.raf);
    this.raf = null;
  }

  private tick = (now: number): void => {
    this.raf = null;
    const target = this.target();
    // Start from where the box really is: the reader or the layout may have moved it.
    let pos = this.pos ?? this.box.scrollTop;
    if (Math.abs(pos - this.box.scrollTop) > 2) pos = this.box.scrollTop;
    const dt = this.last ? Math.min(64, now - this.last) : 16;
    this.last = now;
    const tau = target - pos > CATCH_UP_PX ? CATCH_UP_MS : EASE_MS;
    pos += (target - pos) * (1 - Math.exp(-dt / tau));
    if (Math.abs(target - pos) < 0.5) pos = target;
    this.pos = pos;
    this.write(pos);
    if (pos !== target) this.raf = requestAnimationFrame(this.tick);
  };
}

/**
 * A box that follows its foot while `follow`, by the pixel of `live`'s streaming text when it
 * has one (`live.current` null: eased to the foot), unless the reader has scrolled up in it
 * (`stuck` says whether they are at the foot). `content` marks each delta.
 */
export function useFootFollow(
  box: RefObject<HTMLElement | null>,
  live: RefObject<HTMLElement | null>,
  follow: boolean,
  content: unknown,
  stuck: RefObject<boolean> = { current: true },
): void {
  const follower = useRef<FootFollower | null>(null);
  const isLive = useRef(follow);
  isLive.current = follow;
  const liveEl = useRef(live);
  liveEl.current = live;
  // biome-ignore lint/correctness/useExhaustiveDependencies: `content` marks each delta; the DOM is read, not it
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || !follow) return;
    if (follower.current?.box !== el) {
      follower.current?.cancel();
      follower.current = new FootFollower(el, () =>
        isLive.current ? liveEl.current.current : null,
      );
    }
    if (stuck.current) follower.current.request();
  }, [content, follow]);
  useLayoutEffect(
    () => () => {
      follower.current?.cancel();
      follower.current = null;
    },
    [],
  );
}

/** The streaming Markdown at the end of `box`, as a ref for `useFootFollow`. */
export function liveMarkdownIn(box: RefObject<HTMLElement | null>): RefObject<HTMLElement | null> {
  return {
    get current() {
      const all = box.current?.querySelectorAll<HTMLElement>(".md[data-stream-live]");
      return all?.[all.length - 1] ?? null;
    },
  };
}
