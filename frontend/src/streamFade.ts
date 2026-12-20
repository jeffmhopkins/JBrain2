// The one fade-in every streaming surface shares (owner's pick A of
// `docs/mocks/stream-fade/`, 2026-12-18): text is on screen the moment it arrives, and each new
// word only eases up from transparent over FADE_MS. Nothing is queued, so a fast model reads
// fast and the screen is never behind the box; the old typewriter reveals held text back and
// either trailed Gufo's 200 tok/s or sprinted to catch up.
//
// The fade is painted with the CSS Custom Highlight API rather than per-word spans: the text
// stays exactly the DOM its renderer made (React owns it, and the Markdown renderer rebuilds it
// on every delta), and the fade is a set of Ranges recoloured once a frame on one shared clock.
// A browser without the API, a test DOM, or reduced motion simply shows text as it lands.

import { type RefObject, useEffect, useLayoutEffect, useRef } from "react";

export const FADE_MS = 400;
// What a tool writes (a call being written, a command's output) comes up in half the reply's
// time; reasoning keeps the reply's (owner 2026-12-19: "just the tool running writing.
// Reasoning stays 400").
export const TOOL_FADE_MS = FADE_MS / 2;
// A burst delivered at once (a 50 ms or 250 ms slice) ripples across its words over at most this
// long, so slices stop reading as blocks. It is the only delay the fade ever adds.
export const SPREAD_MS = 80;
// Text already there when a stream is first seen fades in only this far back from its end.
const EXISTING_MAX = 400;
// Opacity steps the fade is drawn in: one highlight per step per text colour.
const LEVELS = 8;

interface Word {
  /** Stream offsets: characters counted since the surface started, not DOM positions. */
  start: number;
  end: number;
  /** When the word starts to show (performance.now() clock). */
  t0: number;
}

interface Surface {
  el: HTMLElement;
  /** Stream characters seen so far. */
  total: number;
  /** The caller counts the stream (its text's front is trimmed); otherwise the DOM is counted. */
  counted: boolean;
  live: Word[];
  lastGrow: number;
  /** Smoothed time between deliveries: a burst spreads across at most of it. */
  gap: number;
  /** The longest a burst ripples across its words. */
  spread: number;
  /** How long a word takes to come up. */
  fade: number;
}

const surfaces = new Set<Surface>();
let raf: number | null = null;
const highlights = new Map<string, Highlight>();
const colourIds = new Map<string, number>();
let sheet: CSSStyleSheet | null = null;

export function fadeSupported(): boolean {
  return (
    typeof CSS !== "undefined" &&
    "highlights" in CSS &&
    typeof Highlight === "function" &&
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches !== true
  );
}

/** Ease-out opacity of a word `age` ms after it starts to show. */
export function fadeAlpha(age: number, ms = FADE_MS): number {
  if (age <= 0) return 0;
  if (age >= ms) return 1;
  const p = age / ms;
  return 1 - (1 - p) ** 3;
}

/** The new words in `added` (which starts at stream offset `from`), each with the time it starts
 *  to show: a burst's words spread evenly across `spread` ms. Leading whitespace rides with its
 *  word. */
export function scheduleWords(added: string, from: number, now: number, spread: number): Word[] {
  const pieces = added.match(/\s*\S+|\s+/g) ?? [];
  const words: Word[] = [];
  let at = from;
  pieces.forEach((p, i) => {
    const delay = pieces.length > 1 ? (spread * i) / pieces.length : 0;
    words.push({ start: at, end: at + p.length, t0: now + delay });
    at += p.length;
  });
  return words;
}

/** The element's last text nodes, in order, covering at least its last `need` characters, and
 *  how many characters they hold. Only a stream's end is ever new, so a long answer is not
 *  walked whole on every delta and frame. */
function tailNodes(el: HTMLElement, need: number): { nodes: Text[]; len: number } {
  const nodes: Text[] = [];
  let len = 0;
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let n = walk.lastChild(); n && len < need; n = walk.previousNode()) {
    nodes.push(n as Text);
    len += (n as Text).data.length;
  }
  nodes.reverse();
  return { nodes, len };
}

function tailText(nodes: Text[]): string {
  let s = "";
  for (const n of nodes) s += n.data;
  return s;
}

/** Take in what arrived since the surface last looked. `total` is the caller's count of stream
 *  characters for a trimmed text; absent, the DOM's own text length is the count. */
function grow(s: Surface, now: number, total?: number): void {
  // The DOM's own length is the count unless the caller counts a trimmed text.
  const domLen = s.counted ? 0 : (s.el.textContent ?? "").length;
  const next = s.counted && total !== undefined ? total : domLen;
  if (next < s.total) {
    // Replaced rather than grown (a restarted stream, a reformatted partial): nothing to fade.
    s.total = next;
    s.live = [];
    return;
  }
  if (next === s.total) return;
  const added = next - s.total;
  // The new characters are the DOM text's end (a trimmed text keeps its newest end).
  const text = tailText(tailNodes(s.el, added).nodes);
  const tail = text.slice(Math.max(0, text.length - added));
  if (s.lastGrow) s.gap = s.gap * 0.7 + (now - s.lastGrow) * 0.3;
  s.lastGrow = now;
  const spread = Math.min(s.spread, s.gap * 0.9);
  s.live.push(...scheduleWords(tail, next - tail.length, now, spread));
  s.total = next;
}

function colourId(colour: string): number {
  let id = colourIds.get(colour);
  if (id !== undefined) return id;
  id = colourIds.size;
  colourIds.set(colour, id);
  if (!sheet) {
    const style = document.createElement("style");
    document.head.append(style);
    sheet = style.sheet;
  }
  // A highlight paints a colour, not an opacity, and its currentColor is not the text's: so each
  // text colour in a fade gets its own steps, mixed toward transparent.
  for (let l = 0; l < LEVELS; l++) {
    const pct = Math.round((l / LEVELS) * 100);
    try {
      sheet?.insertRule(
        `::highlight(sf-${id}-${l}) { color: color-mix(in srgb, ${colour} ${pct}%, transparent); }`,
      );
    } catch {
      // A stylesheet that can't parse the rule paints that step at full colour: no fade, no harm.
    }
  }
  return id;
}

function highlight(name: string): Highlight {
  let h = highlights.get(name);
  if (!h) {
    h = new Highlight();
    highlights.set(name, h);
    CSS.highlights.set(name, h);
  }
  return h;
}

/** Map stream offsets onto the DOM text: the stream's end is the DOM text's end. */
function rangeFor(nodes: Text[], starts: number[], domLen: number, w: Word, total: number) {
  const a = domLen - (total - w.start);
  const b = domLen - (total - w.end);
  if (b <= 0 || a >= domLen) return null;
  const pos = (off: number): [Text, number] => {
    let lo = 0;
    let hi = nodes.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if ((starts[mid] ?? 0) <= off) lo = mid;
      else hi = mid - 1;
    }
    const n = nodes[lo] as Text;
    return [n, Math.min(n.data.length, off - (starts[lo] ?? 0))];
  };
  const r = new Range();
  const [sn, so] = pos(Math.max(0, a));
  const [en, eo] = pos(Math.min(domLen, b) - 1);
  r.setStart(sn, so);
  r.setEnd(en, eo + 1);
  return r;
}

// Text colours by element, kept while any fade runs (a theme switch mid-fade waits for the next).
let colours = new WeakMap<Element, string>();

function paint(now: number): boolean {
  for (const h of highlights.values()) h.clear();
  let running = false;
  for (const s of surfaces) {
    s.live = s.live.filter((w) => now - w.t0 < s.fade);
    if (s.live.length === 0) continue;
    running = true;
    // Only as far back as the oldest word still fading.
    const oldest = Math.min(...s.live.map((w) => w.start));
    const { nodes, len } = tailNodes(s.el, s.total - oldest);
    const starts: number[] = [];
    let at = 0;
    for (const n of nodes) {
      starts.push(at);
      at += n.data.length;
    }
    for (const w of s.live) {
      const r = rangeFor(nodes, starts, len, w, s.total);
      if (!r) continue;
      const parent = r.startContainer.parentElement;
      if (!parent) continue;
      let colour = colours.get(parent);
      if (colour === undefined) {
        colour = getComputedStyle(parent).color;
        colours.set(parent, colour);
      }
      const level = Math.min(LEVELS - 1, Math.floor(fadeAlpha(now - w.t0, s.fade) * LEVELS));
      highlight(`sf-${colourId(colour)}-${level}`).add(r);
    }
  }
  if (!running) colours = new WeakMap();
  return running;
}

/** Paint, and never leave a fade half-drawn: a paint that throws clears every fade, so the text
 *  shows whole, and lets the next delta start the loop again. */
function safePaint(now: number): boolean {
  try {
    return paint(now);
  } catch {
    for (const h of highlights.values()) h.clear();
    for (const s of surfaces) s.live = [];
    return false;
  }
}

function frame(now: number): void {
  raf = null;
  if (safePaint(now)) raf = requestAnimationFrame(frame);
}

function kick(): void {
  // Painted before the browser does, so a new word never shows whole for a frame first.
  const running = safePaint(performance.now());
  if (running && raf === null) raf = requestAnimationFrame(frame);
}

function drop(s: Surface): void {
  surfaces.delete(s);
  kick();
}

export interface FadeOptions {
  /** For a text whose front is trimmed as it grows: the running count of characters streamed. */
  total?: number;
  /** Whether text already there when the stream is first seen fades in too (default) or shows
   *  whole: a list that mounts mid-stream, or a transcript read back on open, shows whole. */
  fadeExisting?: boolean;
  /** The longest a delivered burst ripples across its words. A text that is only read every
   *  few seconds (a Vitals call) spreads each read across the wait for the next. */
  spreadMs?: number;
  /** How long a word takes to come up: the reply's FADE_MS, or TOOL_FADE_MS for a tool's writing. */
  fadeMs?: number;
}

/**
 * Fade in what streams into `ref`'s element. Call it from the component that renders the text,
 * with `content` being whatever changes on each delta (the text itself, usually). While
 * `streaming` is false the element is left alone.
 */
export function useStreamFade(
  ref: RefObject<HTMLElement | null>,
  streaming: boolean,
  content: unknown,
  { total, fadeExisting = true, spreadMs = SPREAD_MS, fadeMs = FADE_MS }: FadeOptions = {},
): void {
  const s = useRef<Surface | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `content` marks each delta; the DOM is read, not it
  useLayoutEffect(() => {
    const el = ref.current;
    if (!streaming || !el || !fadeSupported()) {
      if (s.current) {
        drop(s.current);
        s.current = null;
      }
      return;
    }
    if (s.current && s.current.el !== el) {
      drop(s.current);
      s.current = null;
    }
    if (!s.current) {
      const shown = (el.textContent ?? "").length;
      const now = total ?? shown;
      s.current = {
        el,
        // Only the end of a long text already there fades (a chat opened mid-answer).
        total: fadeExisting ? Math.max(0, now - Math.min(shown, EXISTING_MAX)) : now,
        counted: total !== undefined,
        live: [],
        lastGrow: 0,
        // The first burst ripples as wide as the surface allows; the wait then tracks the stream.
        gap: spreadMs / 0.9,
        spread: spreadMs,
        fade: fadeMs,
      };
      surfaces.add(s.current);
    }
    grow(s.current, performance.now(), total);
    kick();
  }, [streaming, content, total]);
  useEffect(
    () => () => {
      if (s.current) drop(s.current);
      s.current = null;
    },
    [],
  );
}
