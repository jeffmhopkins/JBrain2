// How a box follows text streaming into it: by the pixel, not by the line (owner's pick C of
// `docs/mocks/stream-scroll/`, 2026-12-19: "at like 80+tok/s vertical line pushes is choppy").
// Snapping to the foot on every delta moved the view a whole line in one frame each time the
// newest line wrapped. Instead the view rises by how far the newest line is written: as words
// fill a line it climbs that fraction of a line height, so a line rises one line-height over the
// time it takes to write and a wrap adds nothing. The streaming text keeps one line of runway
// under it (`[data-stream-live]` / `[data-stream-runway]` in styles.css) so the newest line is always in view, and what
// is left (a paragraph break, a card landing, a tool call starting) is eased out over a few
// frames, never jumped. The chat's own answer goes one further (`LiveRunway`): its runway is
// eased, so the chat holds its foot and the card's height is what glides.

import { type RefObject, useLayoutEffect, useRef } from "react";

// Time constant of the spring that carries a box to its target. Growth that lands a line or a
// card at a time is spread over about the wait for the next, so a run of them reads as one
// rise; more than a line behind (a paragraph break, a card landing) closes faster, so it is
// never cut off. A box following its text by the pixel is led in small steps already and
// trails by twice the constant at the text's speed, so its constant is short.
const EASE_MS = 70;
const CATCH_UP_MS = 50;
const CATCH_UP_PX = 24;
const TEXT_EASE_MS = 35;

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
 * A value that glides to its target on a critically damped spring: the speed is continuous, so
 * a target that climbs in steps (a word at a time, a slice of words at once) comes out as one
 * even rise, and it never passes the target. `tau` is the spring's time constant; under a
 * steady climb the value trails by twice that.
 */
export class Glide {
  private x: number | null = null;
  private v = 0;

  get value(): number | null {
    return this.x;
  }

  set(x: number | null): void {
    this.x = x;
    this.v = 0;
  }

  /** Shift value and target alike: what both are measured against moved. */
  shift(by: number): void {
    if (this.x !== null) this.x += by;
  }

  step(target: number, dt: number, tau: number): number {
    if (this.x === null || dt <= 0) {
      this.x ??= target;
      return this.x;
    }
    const y = this.x - target;
    const w = 1 / tau;
    const k = this.v + w * y;
    const e = Math.exp(-w * dt);
    const next = (y + k * dt) * e;
    this.v = (this.v - k * w * dt) * e;
    // Carried past by speed left over from a target that stopped short, or arrived.
    const crossed = y !== 0 && Math.sign(next) !== Math.sign(y);
    if (crossed || (Math.abs(next) < 0.05 && Math.abs(this.v) < 0.005)) {
      this.x = target;
      this.v = 0;
    } else this.x = target + next;
    return this.x;
  }

  get moving(): boolean {
    return this.v !== 0;
  }
}

/** How far down `el`'s laid-out content reaches from its top, clipped or not, or null where
 *  there is no layout to read (a test DOM). */
function contentHeight(el: HTMLElement): number | null {
  if (!el.firstChild) return null;
  const r = document.createRange();
  if (typeof r.getBoundingClientRect !== "function") return null;
  r.selectNodeContents(el);
  const box = r.getBoundingClientRect();
  if (box.height === 0 && box.bottom === 0) return null;
  return box.bottom - el.getBoundingClientRect().top;
}

/** What a runway reports each frame: `deficit` is how far the text has outrun the eased height
 *  (the box sits that far short of its foot until the ease catches up), `moving` whether the
 *  ease has further to go. */
export interface Growth {
  deficit: number;
  moving: boolean;
}

// Room kept under the newest line beyond what is written of it, in lines: about what the ease
// trails by on a fast stream, so the text's own growth is taken out of the runway rather than
// pushed past the box's foot.
const RESERVE_LINES = 0.5;
// The ease's time constant is as long as the reserve allows: the ease trails by twice its time
// constant at the text's speed, so a slow stream is smoothed over longer than a fast one and
// neither outruns its reserve. Text that comes in slices is spread over about the wait for the
// next slice, even past the reserve.
const TAU_MIN_MS = 40;
const TAU_MAX_MS = 140;
const SLICE_TAU_MAX_MS = 180;
// How long the text's speed is averaged over.
const RATE_MS = 500;
// Further off than this (a rewrap, text replaced) is not followed, only landed on.
const JUMP_LINES = 24;

/**
 * The runway under one box's streaming text, eased. The text lands in steps (a word, a wrapped
 * line, a slice of words at once), and a box pinned to its foot showed every step as a jolt
 * (owner 2026-12-20: "it doesn't fluidly scroll, it kind of jitters"). So the element's height
 * is eased instead: the runway (`--live-runway` on the element marked `data-live-runway`) is
 * the eased height less the text's own. Text that lands takes its room out of the runway and
 * nothing moves; the runway then grows back by the pixel, every frame, and that is the only
 * motion. When the stream ends the runway eases shut rather than dropping the card a line.
 */
export class LiveRunway {
  private el: HTMLElement | null = null;
  private applied = 0;
  private readonly glide = new Glide();
  private last = 0;
  private target = 0;
  private grewAt = 0;
  private gap = TAU_MIN_MS;
  /** The text's smoothed speed, px per ms, and the target it was last measured from. */
  private rate = 0;
  private seen: number | null = null;
  private age = 0;
  /** The text whose runway last eased shut while its turn ran on: a turn's answer is let go
   *  while the model calls a tool or reasons, and is taken up again when its words resume. */
  private released: HTMLElement | null = null;
  /** The height the released text stood at when it was let go. */
  private releasedAt = 0;
  /** What the text's box holds past the bottom of its content (a last block's margin), read
   *  whenever the box shows whole, so a clipped box's own height can still be told. */
  private pad: number | null = null;
  private clipped = false;

  /** The text's own height and where the eased height is headed, or null with no layout. */
  private measure(md: HTMLElement | null): { text: number; target: number; lh: number } | null {
    if (md !== this.el && md) {
      this.clear();
      this.el = md;
    }
    const el = this.el;
    if (!el) return null;
    if (!el.isConnected) {
      this.clear();
      return null;
    }
    const height = el.getBoundingClientRect().height;
    // A DOM with no layout (a test's) has nothing to ease; a box clipped to nothing still has.
    if (height === 0 && !this.clipped) return null;
    const content = contentHeight(el);
    let text = height - this.applied;
    if (this.clipped && content !== null && this.pad !== null) text = content + this.pad;
    else if (!this.clipped && content !== null) this.pad = text - content;
    const lh = lineHeight(el);
    const target = md ? text + (lineFill(el) + RESERVE_LINES) * lh : text;
    return { text, target, lh };
  }

  private write(text: number): number {
    const el = this.el;
    const eased = this.glide.value;
    if (!el || eased === null) return 0;
    const runway = Math.max(0, Math.round((eased - text) * 100) / 100);
    if (runway !== this.applied || !el.hasAttribute("data-live-runway")) {
      el.setAttribute("data-live-runway", "");
      el.style.setProperty("--live-runway", `${runway}px`);
      this.applied = runway;
    }
    // Text that outran the ease is clipped to the eased height rather than let out whole: a
    // fast model lands lines faster than any runway holds, and each burst pushed everything
    // under the answer (its steps, the helpers' lanes) down at once, to ease back up after
    // (owner 2026-12-29: "it gets super jumpy"). Clipped, the box grows by the pixel however
    // the words land, and its newest lines rise into view through a short fade.
    const over = this.pad === null ? 0 : text - eased;
    const clip = over > 0.01;
    if (clip) {
      el.setAttribute("data-live-clip", "");
      el.style.setProperty("--live-clip", `${Math.round(eased * 100) / 100}px`);
      el.style.setProperty(
        "--live-clip-fade",
        `${Math.round(Math.min(over, lineHeight(el)) * 100) / 100}px`,
      );
    } else if (this.clipped) this.unclip(el);
    this.clipped = clip;
    return clip ? 0 : Math.max(0, text - eased);
  }

  private unclip(el: HTMLElement): void {
    el.removeAttribute("data-live-clip");
    el.style.removeProperty("--live-clip");
    el.style.removeProperty("--live-clip-fade");
  }

  private clear(): void {
    if (this.el) {
      this.released = this.el;
      this.releasedAt = this.glide.value ?? 0;
    }
    this.el?.removeAttribute("data-live-runway");
    this.el?.style.removeProperty("--live-runway");
    if (this.el) this.unclip(this.el);
    this.el = null;
    this.applied = 0;
    this.clipped = false;
    this.pad = null;
    this.glide.set(null);
    this.last = 0;
    this.rate = 0;
    this.seen = null;
    this.grewAt = 0;
  }

  /** After a delta, before it paints: the text's growth comes out of the runway, so the frame
   *  shows the new words and moves nothing. `md` is the streaming text, null once it settles;
   *  `from` is the height of what the text took the place of when it first showed. */
  hold(md: HTMLElement | null, from = 0): void {
    const m = this.measure(md);
    if (!m) return;
    this.begin(m.text, from);
    this.write(m.text);
  }

  /** Text seen for the first time eases up from nothing, its first words included: they are
   *  growth like any other, and landing them moved the box a line in one frame. Text taken up
   *  again is already on screen, so only its new words are growth: easing it up from nothing
   *  held the view still for half a second, or landed its runway in one frame. Text that took
   *  the place of something (the ghost lines a thinking turn holds for its answer) starts from
   *  that height: from nothing, the bubble lost the ghost's lines in one frame, then took each
   *  of the answer's first lines whole while the ease climbed back to them. */
  private begin(text: number, from = 0): void {
    // Taken up again from where it was let go: its first slice back is growth like any other,
    // and starting from the text as it now stands landed that slice in one frame.
    if (this.glide.value === null)
      this.glide.set(this.el === this.released ? Math.min(text, this.releasedAt) : from);
  }

  /** Land where the ease is headed at once: reduced motion, or nobody is at the foot. */
  jump(md: HTMLElement | null): void {
    const m = this.measure(md);
    if (!m) return;
    this.glide.set(m.target);
    this.last = 0;
    // Landed, not written: none of it counts toward the text's speed.
    this.seen = m.target;
    this.write(m.text);
    if (!md) this.clear();
  }

  /** One frame of the ease. */
  step(md: HTMLElement | null, now: number): Growth | null {
    const m = this.measure(md);
    if (!m) return null;
    this.begin(m.text);
    if (Math.abs(m.target - (this.glide.value ?? 0)) > JUMP_LINES * m.lh) {
      this.glide.set(m.target);
      // Landed, not written: none of it counts toward the text's speed.
      this.seen = m.target;
    }
    if (Math.abs(m.target - this.target) > 0.5) {
      if (this.grewAt) this.gap = this.gap * 0.7 + Math.min(300, now - this.grewAt) * 0.3;
      this.grewAt = now;
      this.target = m.target;
    }
    // A frame after a rest (the follow stopped and started again) is one frame, not the rest.
    const since = now - this.last;
    const dt = this.last && since <= 64 ? Math.max(1, since) : 16;
    this.last = now;
    // Averaged over the stream so far until that is longer than the window: a speed still
    // climbing from nothing read every stream as slow, and its first lines fell behind.
    this.age = this.seen === null ? 0 : this.age + dt;
    const a = Math.min(1, dt / Math.max(dt, Math.min(RATE_MS, this.age)));
    const grew = Math.max(0, m.target - (this.seen ?? m.target));
    this.rate += (grew / dt - this.rate) * a;
    this.seen = m.target;
    const byReserve = this.rate > 0 ? (RESERVE_LINES * m.lh) / (2 * this.rate) : TAU_MAX_MS;
    const tau = Math.max(
      TAU_MIN_MS,
      Math.min(SLICE_TAU_MAX_MS, this.gap * 0.7),
      Math.min(TAU_MAX_MS, byReserve),
    );
    const eased = this.glide.step(m.target, dt, tau);
    const deficit = this.write(m.text);
    const moving = eased !== m.target || this.glide.moving;
    if (!md && !moving) {
      this.clear();
      return null;
    }
    return { deficit, moving };
  }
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
  /** Where the follow has the box, to the part of a pixel: a scroll lands on whole pixels, and
   *  a follow that read its place back off the box lost every step under half of one, so it
   *  stopped a few pixels short of the foot and ran on there. */
  private pos: number | null = null;
  /** Where the box's scroll landed on the last frame, to tell the reader's moves from ours. */
  private landed: number | null = null;
  private readonly ease = new Glide();
  private last = 0;
  private footOffset: number | null = null;
  /** The target of the last frame, so growth that moves by the pixel can be kept to. */
  private aim: number | null = null;

  constructor(
    readonly box: HTMLElement,
    private readonly live: () => HTMLElement | null,
    private readonly onMove?: (top: number) => void,
    /** Whether the reader is still at the foot: checked every frame, so a reader who scrolls up
     *  mid-follow is let go at once rather than pulled back down. */
    private readonly stuck: () => boolean = () => true,
    /** Sizes the box's eased runway (`LiveRunway`) for the frame at `now`, or lands it at once
     *  when `now` is null. While it answers, the box already grows by the pixel on its own, so
     *  it is held on its foot (less the runway's deficit) while near it: easing what already
     *  moves smoothly only trails it, and the trail hid what sits under the text. */
    private readonly grows: (now: number | null) => Growth | null = () => null,
    /** Takes the part of a pixel the scroll could not show. A browser lands a scroll on a whole
     *  CSS pixel, so a slow climb showed as frames that moved one pixel and frames that moved
     *  none, plainest on a dense 120 Hz screen (owner 2026-12-20). While the follow moves, the
     *  host shifts the box by this remainder (`shiftBySubpixel`) and the text moves by the
     *  device pixel instead. Null once the follow rests: the shift comes off. */
    private readonly fine?: (px: number | null) => void,
    /** Runs first each frame, before the box's place is read: a host that holds a shrink's
     *  lost height as room (`ShrinkCushion`) takes this frame's shrink (a panel gliding shut)
     *  before the follow reads the clamp it made as somebody else's move. */
    private readonly before?: () => void,
  ) {}

  /** How far the box's true foot lies past the whole pixel its scroll range ends on. The foot is
   *  read off the box's last child, and the scroll range can end a fixed way past that (a turn
   *  whose Thinking line pulls its bubble's padding in ends 4.5px on): that fixed part is held
   *  in `footOffset` and only what moves against it is the rounding. Refusing any end that was
   *  not flush left every such turn moving by the whole pixel (owner 2026-12-21: "still a little
   *  jittery ... if both thinking and main agent reply"). */
  private footRemainder(): number {
    const b = this.box;
    const end = b.lastElementChild;
    if (!end) return 0;
    const pad = Number.parseFloat(getComputedStyle(b).paddingBottom) || 0;
    const bottom =
      end.getBoundingClientRect().bottom - b.getBoundingClientRect().top - b.clientTop + pad;
    const d = bottom + b.scrollTop - b.scrollHeight;
    // The rounding is within half a pixel of the fixed part, which need not be a whole number
    // (it scales with the font), so it is found rather than rounded to: wherever the reading
    // strays past half a pixel the fixed part is drawn after it, and within a pixel of growth
    // it sits at the middle of the readings. Further off, the layout under the foot changed
    // (a panel opened, a card landed) and it is taken again.
    const k = this.footOffset;
    // A foot that is flush, the usual one, is right from the first reading.
    if (k === null || Math.abs(d - k) > 1.01) this.footOffset = Math.round(d);
    else if (d - k > 0.5) this.footOffset = d - 0.5;
    else if (d - k < -0.5) this.footOffset = d + 0.5;
    return d - (this.footOffset ?? d);
  }

  private target(): number {
    const b = this.box;
    // Asked first: naming the live text may size its runway, which the foot must include.
    const text = this.live();
    const foot = Math.max(0, b.scrollHeight - b.clientHeight);
    if (!text) return foot;
    return Math.min(foot, followTarget(foot, lineFill(text), lineHeight(text)));
  }

  /** Where the follow last put the box, whatever has moved it since (a clamp, the reader). */
  wrote: number | null = null;

  private write(top: number): void {
    this.box.scrollTop = top;
    this.wrote = this.box.scrollTop;
    this.onMove?.(this.box.scrollTop);
  }

  /** Jump to the target now: a chat just opened, or motion is reduced. With no streaming text
   *  the target is the foot, written as the full height so the browser clamps it (the box may
   *  grow before it lays out). */
  snap(): void {
    this.cancel();
    // Sized here too: under reduced motion every re-pin is a snap, a rewrap's included.
    this.grows(null);
    const text = this.live();
    this.pos = null;
    this.landed = null;
    this.aim = null;
    this.write(text ? this.target() : this.box.scrollHeight);
  }

  request(): void {
    // Growth with no text streaming (a tool call's row and draft window, a card) is eased to
    // the foot too: snapping it jumped the view whenever a turn went from reasoning to a tool
    // (owner, 2026-12-19).
    if (reducedMotion() || typeof requestAnimationFrame === "undefined") {
      // A reader scrolled up keeps their place: only what grows under them lands.
      if (this.stuck()) this.snap();
      else this.grows(null);
      return;
    }
    // Asked again: the host still has the reader at the foot, so a move since the last frame
    // is not read as the reader's. The follow keeps its place and speed all the same: asked
    // with every word, one that started over each time moved in a jolt per word.
    this.landed = null;
    if (this.raf !== null) return;
    this.last = 0;
    this.raf = requestAnimationFrame(this.tick);
  }

  cancel(): void {
    if (this.raf !== null) cancelAnimationFrame(this.raf);
    this.raf = null;
    this.fine?.(null);
  }

  private tick = (now: number): void => {
    this.raf = null;
    this.before?.();
    // Something other than the follower moved the box (the reader, mid-drag): let go.
    const at = this.box.scrollTop;
    const moved = this.landed !== null && Math.abs(this.landed - at) > 2;
    if (!this.stuck() || moved) {
      this.pos = null;
      this.landed = null;
      this.aim = null;
      this.fine?.(null);
      // Nobody is following, but what grows under the reader still eases rather than landing:
      // landed, a fast reply's every burst threw the steps and lanes under it down at once.
      let growth: Growth | null = null;
      try {
        growth = this.grows(now);
      } catch {
        // Unmeasurable: it is sized again at the next delta.
      }
      if (growth?.moving) this.raf = requestAnimationFrame(this.tick);
      return;
    }
    let target: number;
    let growth: Growth | null = null;
    let text = false;
    // The follow's own place while the box is still on it; anything else moved the box (it
    // clamped as its content shrank, the host snapped it), and the follow starts from there.
    const kept = this.pos !== null && Math.abs(this.pos - at) <= 1;
    let pos = kept && this.pos !== null ? this.pos : at;
    if (!kept) this.ease.set(pos);
    let remainder = 0;
    try {
      growth = this.grows(now);
      text = this.live() !== null;
      target = this.target();
      // Short of the foot by what the runway has yet to ease, but never back up the box to
      // get there: it waits where it is until the ease passes it.
      if (growth?.deficit) target = Math.max(Math.min(target, pos), target - growth.deficit);
    } catch {
      // A measurement that fails lands on the foot, as before the follow existed.
      this.snap();
      return;
    }
    const dt = this.last ? Math.min(64, now - this.last) : 16;
    this.last = now;
    // The runway already moves the box by the pixel: easing that again only trails it. So the
    // follow moves as the foot does, and eases on only what it was still short by (an ease to a
    // card under way). Landed whole, that gap moved the view up to a line in one frame; eased
    // with the rest, the follow trailed every surge of the reply.
    const step = this.aim === null ? 0 : target - this.aim;
    if (growth && kept && this.aim !== null && Math.abs(step) < CATCH_UP_PX) {
      this.ease.shift(step);
      pos += step;
    } else if (growth && this.aim === null && Math.abs(target - pos) < CATCH_UP_PX) {
      // The first frame of a follow: the box sat on its foot, and the growth is the runway's.
      pos = target;
      this.ease.set(pos);
    }
    const tau = text ? TEXT_EASE_MS : target - pos > CATCH_UP_PX ? CATCH_UP_MS : EASE_MS;
    pos = this.ease.step(target, dt, tau);
    this.aim = target;
    // The scroll range's rounding only shows with the box on its foot.
    const foot = this.box.scrollHeight - this.box.clientHeight;
    if (this.fine && pos === target && Math.abs(foot - pos) < 0.5) remainder = this.footRemainder();
    this.write(pos);
    // Where the box really landed (it clamps), so the next frame's check compares like with like.
    this.landed = this.box.scrollTop;
    this.pos = pos;
    const going = pos !== target || this.ease.moving || growth?.moving === true;
    // The part of a pixel the scroll could not show, whatever is moving the box: the runway,
    // or an ease to a line or a card that just landed.
    this.fine?.(going ? this.landed - (pos + remainder) : null);
    if (going) this.raf = requestAnimationFrame(this.tick);
  };
}

/** Shift a followed box by the part of a pixel its scroll could not show (`FootFollower`'s
 *  `fine`), to the nearest device pixel so its text stays sharp; null takes the shift off.
 *  A shift of nothing is still written while the follow runs: a box that gained and lost its
 *  transform from frame to frame would be re-layered each time. While shifted the box is what
 *  anything `position: fixed` inside it is placed against, so a host mounts its overlays
 *  outside the box (components/overlayRoot.tsx). */
export function shiftBySubpixel(box: HTMLElement, px: number | null): void {
  const dpr = window.devicePixelRatio || 1;
  const snapped = px === null ? 0 : Math.round(px * dpr) / dpr;
  const value = px === null || Math.abs(snapped) > 1 ? "" : `0 ${snapped}px`;
  if (box.style.translate !== value) box.style.translate = value;
}

/**
 * A box that follows its foot while `follow`, by the pixel of `live`'s streaming text when it
 * has one (`live.current` null: eased to the foot), unless the reader has scrolled up in it
 * (`stuck` says whether they are at the foot). `content` marks each delta. `shift` names what
 * holds the box's content, to be moved by the part of a pixel the scroll cannot show: the
 * content and not the box, whose own edges would shimmer. It must sit inside the box's padding,
 * so that moving it never changes how far the box scrolls.
 */
export function useFootFollow(
  box: RefObject<HTMLElement | null>,
  live: RefObject<HTMLElement | null>,
  follow: boolean,
  content: unknown,
  stuck: RefObject<boolean> = { current: true },
  shift?: RefObject<HTMLElement | null>,
  /** Sees each position the follow writes (`useStickToFoot`'s `followed`). */
  onMove?: (el: HTMLElement, top: number) => void,
): void {
  const onMoveRef = useRef(onMove);
  onMoveRef.current = onMove;
  const follower = useRef<FootFollower | null>(null);
  const shiftRef = useRef(shift);
  shiftRef.current = shift;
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
        (top) => onMoveRef.current?.(el, top),
        // Checked every frame, so a reader who scrolls up mid-follow is let go at once. Not
        // `follow`: an ease under way when the stream settles still finishes at the foot.
        () => stuckRef.current.current !== false,
        undefined,
        (px) => {
          const inner = shiftRef.current?.current;
          if (inner) shiftBySubpixel(inner, px);
        },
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
  stick: { current: boolean };
  onScroll: (e: { currentTarget: HTMLElement }) => void;
  /** For a follow that reports its own writes (`useFootFollow`'s `onMove`): once its moves are
   *  known, any move up is the reader's and lets go at once. Under a finger the follow re-pins
   *  every frame, so a drag never got a line clear of the foot between two of them and the box
   *  stayed held to it while it streamed (owner 2026-12-24). */
  followed: (el: HTMLElement, top: number) => void;
} {
  const reported = useRef(false);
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
    const letGo = reported.current ? 1 : Math.max(slack, LETGO_PX);
    if (el.scrollTop < prev - 1 && fromFoot > letGo) stick.current = false;
    else if (fromFoot <= slack) stick.current = true;
  }).current;
  const followed = useRef((el: HTMLElement, top: number) => {
    reported.current = true;
    last.current = { el, top };
  }).current;
  return { stick, onScroll, followed };
}

// Time constant of the room a shrink leaves easing shut.
const ROOM_TAU_MS = 110;

/**
 * Room held under a followed box's content when the content shrinks at its foot, eased shut
 * after. A box on its foot that loses height clamps its scroll, so what is on screen dropped by
 * the whole loss in one frame: the helpers' lanes standing down as a turn settles took the
 * answer down a quarter of the screen at once. Held, the lost height is given back as room (the
 * `--settle-room` the box draws under its content) and the view is put back where it was; the
 * room then eases shut while the follow keeps the foot, so the content slides down instead.
 */
export class ShrinkCushion {
  private readonly glide = new Glide();
  private room = 0;
  private seen: number | null = null;
  private last = 0;
  /** A line of the turn on screen and how far down the content it stood at the last look, so
   *  a shrink above it (a marker standing down) can be told from one under it. */
  private mark: { el: Element; at: number } | null = null;

  constructor(
    readonly box: HTMLElement,
    private readonly anchor: () => Element | null = () => null,
  ) {}

  /** After the content changed, before it paints. `top` is where the follow last had the box;
   *  `live` whether a shrink now is the turn's own (anything else lands as it is). What went
   *  above the anchor is taken out of the view's place, so nothing on screen moves for it;
   *  what went under it is given back as room, so the clamp it made is undone. */
  hold(top: number | null, live: boolean): void {
    const b = this.box;
    const content = b.scrollHeight - this.room;
    const prev = this.mark;
    this.look();
    const above = prev && this.mark?.el === prev.el ? Math.min(0, this.mark.at - prev.at) : 0;
    if (live && top !== null && this.seen !== null && content < this.seen - 0.5) {
      const want = Math.max(0, top + above);
      const room = Math.max(this.glide.value ?? 0, want - (content - b.clientHeight));
      if (room > this.room + 0.5) {
        this.room = room;
        this.glide.set(room);
        this.last = 0;
        this.write();
      }
      if (b.scrollTop < want - 0.5) b.scrollTop = want;
    }
    this.seen = content;
  }

  private look(): void {
    const el = this.anchor();
    if (!el) {
      this.mark = null;
      return;
    }
    const at = el.getBoundingClientRect().top - this.box.getBoundingClientRect().top;
    this.mark = { el, at: at + this.box.scrollTop };
  }

  /** One frame of the room easing shut, or null once it is. */
  step(now: number): Growth | null {
    if (this.room <= 0) return null;
    const dt = this.last ? Math.min(64, Math.max(1, now - this.last)) : 16;
    this.last = now;
    this.room = this.glide.step(0, dt, ROOM_TAU_MS);
    if (this.room < 0.5) {
      this.room = 0;
      this.glide.set(null);
    }
    this.write();
    return { deficit: 0, moving: this.room > 0 };
  }

  /** Drop the room at once: the reader let go, or a different chat opened. */
  reset(): void {
    this.room = 0;
    this.glide.set(null);
    this.seen = null;
    this.write();
  }

  private write(): void {
    if (this.room > 0)
      this.box.style.setProperty("--settle-room", `${Math.round(this.room * 100) / 100}px`);
    else this.box.style.removeProperty("--settle-room");
  }
}
