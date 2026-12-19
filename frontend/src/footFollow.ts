// How a box follows text streaming into it: by the pixel, not by the line (owner's pick C of
// `docs/mocks/stream-scroll/`, 2026-12-19: "at like 80+tok/s vertical line pushes is choppy").
// Snapping to the foot on every delta moved the view a whole line in one frame each time the
// newest line wrapped. Instead the view rises by how far the newest line is written: as words
// fill a line it climbs that fraction of a line height, so a line rises one line-height over the
// time it takes to write and a wrap adds nothing. The streaming text keeps one line of runway
// under it (`[data-stream-live]` / `[data-stream-runway]` in styles.css) so the newest line is always in view, and what
// is left (a paragraph break, a card landing, a tool call starting) is eased out over a few
// frames, never jumped.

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
  // A DOM with no layout (a test's) has no rects to read: treat the line as full.
  if (typeof r.getClientRects !== "function") return 1;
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

export function lineHeight(el: HTMLElement): number {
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
    /** Whether the reader is still at the foot: checked every frame, so a reader who scrolls up
     *  mid-follow is let go at once rather than pulled back down. */
    private readonly stuck: () => boolean = () => true,
    /** Whether the box now grows by the pixel on its own (a runway as tall as the newest line
     *  is written, sized by this call): then it is held on its foot while near it, since easing
     *  what already moves smoothly only trails it, and the trail hid what sits under the text. */
    private readonly grows: () => boolean = () => false,
  ) {}

  private target(): number {
    const b = this.box;
    // Asked first: naming the live text may size its runway, which the foot must include.
    const text = this.live();
    const foot = Math.max(0, b.scrollHeight - b.clientHeight);
    if (!text) return foot;
    return Math.min(foot, followTarget(foot, lineFill(text), lineHeight(text)));
  }

  private write(top: number): void {
    this.box.scrollTop = top;
    this.onMove?.(this.box.scrollTop);
  }

  /** Jump to the target now: a chat just opened, or motion is reduced. With no streaming text
   *  the target is the foot, written as the full height so the browser clamps it (the box may
   *  grow before it lays out). */
  snap(): void {
    this.cancel();
    // Sized here too: under reduced motion every re-pin is a snap, a rewrap's included.
    this.grows();
    const text = this.live();
    this.pos = text ? this.target() : null;
    this.write(text ? this.target() : this.box.scrollHeight);
  }

  request(): void {
    // Growth with no text streaming (a tool call's row and draft window, a card) is eased to
    // the foot too: snapping it jumped the view whenever a turn went from reasoning to a tool
    // (owner, 2026-12-19).
    if (reducedMotion() || typeof requestAnimationFrame === "undefined") {
      this.snap();
      return;
    }
    // Asked again: the host still has the reader at the foot, so go on from wherever the box
    // now is rather than reading a move since the last frame as the reader's.
    this.pos = null;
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
    // Something other than the follower moved the box (the reader, mid-drag): let go.
    const moved = this.pos !== null && Math.abs(this.pos - this.box.scrollTop) > 2;
    if (!this.stuck() || moved) {
      this.pos = null;
      return;
    }
    let target: number;
    let held = false;
    try {
      held = this.grows();
      target = this.target();
    } catch {
      // A measurement that fails lands on the foot, as before the follow existed.
      this.snap();
      return;
    }
    let pos = this.pos ?? this.box.scrollTop;
    const dt = this.last ? Math.min(64, now - this.last) : 16;
    this.last = now;
    const tau = target - pos > CATCH_UP_PX ? CATCH_UP_MS : EASE_MS;
    pos += (target - pos) * (1 - Math.exp(-dt / tau));
    if (Math.abs(target - pos) < (held ? CATCH_UP_PX : 0.5)) pos = target;
    this.write(pos);
    // Where the box really landed (it clamps), so the next frame's check compares like with like.
    this.pos = this.box.scrollTop;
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
  const stuckRef = useRef(stuck);
  stuckRef.current = stuck;
  // biome-ignore lint/correctness/useExhaustiveDependencies: `content` marks each delta; the DOM is read, not it
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || !follow) return;
    const fresh = follower.current?.box !== el;
    if (fresh) {
      follower.current?.cancel();
      follower.current = new FootFollower(
        el,
        () => (isLive.current ? liveEl.current.current : null),
        undefined,
        // Checked every frame, so a reader who scrolls up mid-follow is let go at once. Not
        // `follow`: an ease under way when the stream settles still finishes at the foot.
        () => stuckRef.current.current !== false,
      );
    }
    if (!stuck.current || !follower.current) return;
    // A box seen for the first time opens at its foot; after that it is followed.
    if (fresh) follower.current.snap();
    else follower.current.request();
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

const followers = new WeakMap<HTMLElement, FootFollower>();

/** The box that scrolls `el`: its nearest ancestor set to scroll vertically, whether or not it
 *  overflows yet. Never the page: easing the whole document (under a phone's keyboard, say) is
 *  not what bringing a log's end into view means. */
function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) {
    const y = getComputedStyle(p).overflowY;
    if (y === "auto" || y === "scroll") return p;
  }
  return null;
}

/** Bring the end of a live log into view by easing its scroll box to the foot, in place of a
 *  `scrollIntoView` jump: for whole lines that land at once (a game's new line). */
export function easeIntoView(end: HTMLElement | null): void {
  if (!end) return;
  const box = scrollParent(end);
  if (!box) return;
  let f = followers.get(box);
  if (!f) {
    f = new FootFollower(box, () => null);
    followers.set(box, f);
  }
  f.request();
}

/**
 * Whether the reader is at a followed box's foot, for its `onScroll`. Only the reader moving up
 * lets go: the follow's own scrolls are downward and land short of the foot mid-ease, so a
 * "near the foot" test alone read them as the reader leaving and stranded the follow.
 * Returning within `slack` of the foot takes hold again.
 */
const LETGO_PX = 40;

export function useStickToFoot(slack = 16): {
  stick: RefObject<boolean>;
  onScroll: (e: { currentTarget: HTMLElement }) => void;
} {
  const stick = useRef(true);
  // Measured on one element: a pane remounted (a new phase's) starts its own count, or the
  // old pane's depth would read its first follow step as the reader going up.
  const last = useRef<{ el: HTMLElement | null; top: number }>({ el: null, top: 0 });
  const onScroll = useRef((e: { currentTarget: HTMLElement }) => {
    const el = e.currentTarget;
    const prev = last.current.el === el ? last.current.top : el.scrollTop;
    last.current = { el, top: el.scrollTop };
    const fromFoot = el.scrollHeight - el.scrollTop - el.clientHeight;
    // Past a line from the foot: the follow itself can step up by under a line when the live
    // text's last line gets shorter (a cursor line replaced by output).
    if (el.scrollTop < prev - 1 && fromFoot > Math.max(slack, LETGO_PX)) stick.current = false;
    else if (fromFoot <= slack) stick.current = true;
  }).current;
  return { stick, onScroll };
}
