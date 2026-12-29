// New words in the Omnibox fade in the way a streaming reply's do (owner, 2026-12-28: "it fades
// in the same way that when agents are typing into a reply ... as dictation or maybe even any
// input puts letters into the box").
//
// A textarea's text is not in the DOM, so neither the reply's highlights (streamFade.ts) nor a
// span can touch one word of it. While a fade runs, the box's own text goes transparent (its
// caret stays) and a copy laid exactly over it draws the text instead, with each new word easing
// up from transparent. Once the last word is up the copy goes away, so the box is only ever
// itself when nothing is fading: selection and scrolling are the textarea's own again within
// FADE_MS of the last new word.
//
// Words the box already showed never fade again: a dictated phrase that lands over its own live
// words, or a live guess that revises one word, fades only what is new. And a letter typed into
// a word the keyboard is composing doesn't fade, because the composing underline is drawn in the
// text's color and would vanish with it; whole words it adds do, which is how JBrain
// Keyboard shows its live dictation (owner, 2026-12-29: "the fade-in of transcribed words only
// worked for the initial and then after that, it just came in solid").
//
// Its own component, so a keystroke re-renders the copy and not the whole composer.

import { type CSSProperties, type RefObject, useLayoutEffect, useRef, useState } from "react";
import { FADE_MS } from "../streamFade";

// A phrase that lands at once ripples across its words, at most this long in all.
const WORD_STEP_MS = 40;
const SPREAD_MAX_MS = 400;
// More new words than this at once (a note loaded to edit, a long paste) just show.
const MOST_WORDS = 200;
// Words taken out this recently are still on screen as far as the eye goes: a dictated phrase
// clears its live words and then lands, and those words must not blink.
const GONE_FOR_MS = 1500;

// What a copy must share with the box to wrap and sit exactly where its text does.
const COPIED = [
  "fontFamily",
  "fontSize",
  "fontWeight",
  "fontStyle",
  "fontStretch",
  "fontVariant",
  "fontFeatureSettings",
  "fontVariationSettings",
  "fontKerning",
  "textRendering",
  "hyphens",
  "lineHeight",
  "letterSpacing",
  "wordSpacing",
  "textTransform",
  "textIndent",
  "textAlign",
  "direction",
  "tabSize",
  "paddingTop",
  "paddingRight",
  "paddingBottom",
  "paddingLeft",
  "borderTopWidth",
  "borderRightWidth",
  "borderBottomWidth",
  "borderLeftWidth",
  "boxSizing",
  "overflowWrap",
  "wordBreak",
] as const;

export interface FadingWord {
  start: number;
  end: number;
  /** When it starts to show, on the performance.now() clock. */
  t0: number;
}

interface Change {
  at: number;
  was: string;
  text: string;
}

function reducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

/** Where `next` differs from `prev`: what was there (`was`), what is there now (`text`), and
 *  where it starts. Null when nothing changed. */
export function changed(prev: string, next: string): Change | null {
  if (prev === next) return null;
  let a = 0;
  const most = Math.min(prev.length, next.length);
  while (a < most && prev[a] === next[a]) a++;
  let b = 0;
  while (b < most - a && prev[prev.length - 1 - b] === next[next.length - 1 - b]) b++;
  return { at: a, was: prev.slice(a, prev.length - b), text: next.slice(a, next.length - b) };
}

/** Words a keyboard added to what it is composing, rather than a word it is still making: its
 *  live dictation puts in a word and its space at a time (" it"), or a first word whole. Letters
 *  typed one by one, a completion of the word under the caret ("hel" to "helicopter"), or a
 *  correction (something taken out too) are the keyboard's own and keep its underline. */
export function addsWords(change: Change, before: string): boolean {
  if (change.was !== "") return false;
  if (/\s\S/.test(change.text)) return true;
  const atWordStart = change.at === 0 || /\s/.test(before[change.at - 1] ?? "");
  return atWordStart && change.text.trim().length > 1;
}

/** A word as the eye takes it: "Hello," reads as the "hello" that was there. */
export function plain(word: string): string {
  return word.toLowerCase().replace(/[^\p{L}\p{N}']/gu, "");
}

/** The words of `added` (at `at`) to fade, each with when it starts to show: a burst ripples
 *  across them. A word the eye already saw (in `seen`) shows at once. Leading spaces ride with
 *  their word. */
export function wordsOf(
  added: string,
  at: number,
  now: number,
  seen: ReadonlySet<string> = new Set(),
): FadingWord[] {
  const pieces = added.match(/\s*\S+|\s+/g) ?? [];
  const isNew = (p: string) => p.trim() !== "" && !seen.has(plain(p));
  const fresh = pieces.filter(isNew).length;
  if (fresh > MOST_WORDS) return [];
  const spread = Math.min(SPREAD_MAX_MS, WORD_STEP_MS * Math.max(0, fresh - 1));
  const words: FadingWord[] = [];
  let pos = at;
  let i = 0;
  for (const p of pieces) {
    if (isNew(p)) {
      words.push({
        start: pos,
        end: pos + p.length,
        t0: now + (fresh > 1 ? (spread * i) / (fresh - 1) : 0),
      });
      i++;
    }
    pos += p.length;
  }
  return words;
}

/** The words still fading once `change` is made at `now`: moved along by what went in ahead of
 *  them, gone where the change touched them; and a letter typed onto a word still coming up
 *  joins it, rather than each letter fading on its own. */
export function carried(live: FadingWord[], change: Change, now: number): FadingWord[] {
  const grew = change.text.length - change.was.length;
  const cut = change.at + change.was.length;
  const kept: FadingWord[] = [];
  for (const w of live) {
    if (now - w.t0 >= FADE_MS) continue;
    if (w.end <= change.at) {
      const joins = w.end === change.at && change.was === "" && /^\S+$/.test(change.text);
      kept.push(joins ? { ...w, end: w.end + change.text.length } : w);
    } else if (w.start >= cut) {
      kept.push({ ...w, start: w.start + grew, end: w.end + grew });
    }
  }
  return kept;
}

/** Where the box sits in the element both it and the copy are placed in. From the rects, not
 *  offsetTop/Left, which round: half a pixel off reads as a blur. */
function placed(el: HTMLElement): { top: string; left: string; width: string; height: string } {
  const box = el.getBoundingClientRect();
  const holder = el.offsetParent as HTMLElement | null;
  const base = holder?.getBoundingClientRect();
  const top =
    base && holder ? box.top - base.top - holder.clientTop + holder.scrollTop : el.offsetTop;
  const left = base && holder ? box.left - base.left - holder.clientLeft : el.offsetLeft;
  return {
    top: `${top}px`,
    left: `${left}px`,
    width: `${box.width || el.offsetWidth}px`,
    height: `${box.height || el.offsetHeight}px`,
  };
}

/** One new word. Its delay is set when it mounts and never again: a running animation given a
 *  new delay jumps ahead, so a redraw mid-fade must leave it alone. Negative picks the word up
 *  where it was, for one remounted because the text before it changed. */
function Word({ text, t0 }: { text: string; t0: number }) {
  const [delay] = useState(() => Math.round(t0 - performance.now()));
  return (
    <span
      className="box-fade-word"
      style={{ animationDelay: `${delay}ms`, animationDuration: `${FADE_MS}ms` }}
    >
      {text}
    </span>
  );
}

interface Shown {
  text: string;
  words: FadingWord[];
  style: CSSProperties;
}

/** Laid over `box` (as its next sibling) while its new words fade in. */
export function BoxFade({
  box,
  text,
}: {
  box: RefObject<HTMLTextAreaElement | null>;
  text: string;
}) {
  const prev = useRef(text);
  const live = useRef<FadingWord[]>([]);
  const gone = useRef<{ words: Set<string>; at: number } | null>(null);
  const composing = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const style = useRef<CSSProperties | null>(null);
  const [shown, setShown] = useState<Shown | null>(null);
  const copy = useRef<HTMLDivElement | null>(null);

  const end = useRef(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    live.current = [];
    style.current = null;
    setShown(null);
  }).current;

  // The box's text is see-through only while the copy draws it.
  const on = shown !== null;
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || !on) return;
    el.style.caretColor = String(style.current?.color ?? "");
    el.style.color = "transparent";
    return () => {
      el.style.color = "";
      el.style.caretColor = "";
    };
  }, [on, box]);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    // On an update, not a bare start: Gboard opens a composition just for a caret resting in a
    // word, which would otherwise stop every dictated phrase after it from fading.
    const start = () => {
      composing.current = true;
    };
    const stop = () => {
      composing.current = false;
    };
    el.addEventListener("compositionupdate", start);
    el.addEventListener("compositionend", stop);
    return () => {
      el.removeEventListener("compositionupdate", start);
      el.removeEventListener("compositionend", stop);
    };
  }, [box]);

  useLayoutEffect(() => {
    const before = prev.current;
    prev.current = text;
    const el = box.current;
    const change = changed(before, text);
    if (!change || !el) return;
    const now = performance.now();
    const recent = (): Set<string> =>
      gone.current && now - gone.current.at < GONE_FOR_MS ? gone.current.words : new Set();
    if (change.was.trim()) {
      const words = change.was.split(/\s+/).map(plain).filter(Boolean);
      gone.current = { words: new Set([...recent(), ...words]), at: now };
    }
    const fresh =
      reducedMotion() || (composing.current && !addsWords(change, before))
        ? []
        : wordsOf(change.text, change.at, now, recent());
    const kept = carried(live.current, change, now);
    // A letter that joined a word still coming up is that word's, not one of its own.
    const words = [
      ...kept,
      ...fresh.filter((f) => !kept.some((k) => f.start < k.end && f.end > k.start)),
    ].sort((x, y) => x.start - y.start);
    live.current = words;
    if (words.length === 0) {
      end();
      return;
    }
    // Read once a fade, while the box still shows its own color: once it is see-through, its
    // computed color is transparent.
    if (!style.current) {
      const css = getComputedStyle(el);
      const s: Record<string, string | number> = {
        position: "absolute",
        margin: 0,
        borderStyle: "solid",
        borderColor: "transparent",
        background: "transparent",
        whiteSpace: "pre-wrap",
        overflow: "hidden",
        pointerEvents: "none",
        color: css.color,
      };
      for (const k of COPIED) s[k] = css[k];
      style.current = s as CSSProperties;
    }
    setShown({ text, words, style: style.current });
    let last = 0;
    for (const w of words) last = Math.max(last, w.t0);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(end, last - now + FADE_MS + 20);
  }, [text, box, end]);

  useLayoutEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  // The copy follows the box as it grows to fit a new line, and as it scrolls once it is
  // at its cap: the box is sized after its text is set, so the copy can't be sized once.
  useLayoutEffect(() => {
    const el = box.current;
    if (!on || !el) return;
    const follow = () => {
      const c = copy.current;
      if (!c) return;
      Object.assign(c.style, placed(el));
      c.scrollTop = el.scrollTop;
    };
    follow();
    el.addEventListener("scroll", follow);
    const sized = typeof ResizeObserver === "function" ? new ResizeObserver(follow) : null;
    sized?.observe(el);
    return () => {
      el.removeEventListener("scroll", follow);
      sized?.disconnect();
    };
  }, [on, box]);

  if (!shown) return null;
  const parts: (string | ReturnType<typeof Word>)[] = [];
  let at = 0;
  for (const w of shown.words) {
    if (w.start > at) parts.push(shown.text.slice(at, w.start));
    parts.push(
      <Word key={`${w.start}-${w.t0}`} text={shown.text.slice(w.start, w.end)} t0={w.t0} />,
    );
    at = w.end;
  }
  if (at < shown.text.length) parts.push(shown.text.slice(at));
  // A line the text ends on still takes its height, as in the box.
  parts.push("\u200b");
  return (
    <div ref={copy} className="box-fade" aria-hidden="true" style={shown.style}>
      {parts}
    </div>
  );
}
