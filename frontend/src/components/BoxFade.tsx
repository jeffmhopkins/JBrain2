// New words in the Omnibox fade in the way a streaming reply's do (owner, 2026-12-28: "it fades
// in the same way that when agents are typing into a reply ... as dictation or maybe even any
// input puts letters into the box").
//
// A textarea's text is not in the DOM, so neither the reply's highlights (streamFade.ts) nor a
// span can touch one word of it. While a fade runs, the box's own text goes transparent (its
// caret stays) and a copy laid exactly over it draws the text instead, with each new word easing
// up from transparent. Once the last word is up the copy goes away, so the box is only ever
// itself when nothing is fading: selection, the keyboard's composing underline and scrolling
// are the textarea's own again within FADE_MS of the last change.

import {
  type CSSProperties,
  type ReactNode,
  type RefObject,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { FADE_MS } from "../streamFade";

// A phrase that lands at once ripples across its words, at most this long in all.
const WORD_STEP_MS = 40;
const SPREAD_MAX_MS = 400;

// What a copy must share with the box to wrap and sit exactly where its text does.
const COPIED = [
  "fontFamily",
  "fontSize",
  "fontWeight",
  "fontStyle",
  "fontStretch",
  "fontVariant",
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

interface FadingWord {
  start: number;
  end: number;
  /** When it starts to show, on the performance.now() clock. */
  t0: number;
}

interface Shown {
  text: string;
  words: FadingWord[];
  style: CSSProperties;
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

function reducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

/** Where `next` differs from `prev`: the text put in, and where it starts. Null for a change
 *  that only took text out. */
export function inserted(prev: string, next: string): { at: number; text: string } | null {
  if (next.length === 0) return null;
  let a = 0;
  const most = Math.min(prev.length, next.length);
  while (a < most && prev[a] === next[a]) a++;
  let b = 0;
  while (b < most - a && prev[prev.length - 1 - b] === next[next.length - 1 - b]) b++;
  const text = next.slice(a, next.length - b);
  return text ? { at: a, text } : null;
}

/** The words of `added`, each with when it starts to show: a burst ripples across them.
 *  Leading spaces ride with their word. */
export function wordsOf(added: string, at: number, now: number): FadingWord[] {
  const pieces = added.match(/\s*\S+|\s+/g) ?? [];
  const spread = Math.min(SPREAD_MAX_MS, WORD_STEP_MS * (pieces.length - 1));
  let pos = at;
  return pieces.map((p, i) => {
    const w = {
      start: pos,
      end: pos + p.length,
      t0: now + (pieces.length > 1 ? (spread * i) / (pieces.length - 1) : 0),
    };
    pos += p.length;
    return w;
  });
}

/** The copy over the box while its new words fade in, or null; and the class the box takes
 *  meanwhile. */
export function useBoxFade(
  ref: RefObject<HTMLTextAreaElement | null>,
  text: string,
): { overlay: ReactNode; boxStyle: CSSProperties | undefined } {
  const prev = useRef(text);
  const [shown, setShown] = useState<Shown | null>(null);
  const live = useRef<FadingWord[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [colour, setColour] = useState("");

  useLayoutEffect(() => {
    const before = prev.current;
    prev.current = text;
    const el = ref.current;
    if (before === text || !el) return;
    const put = inserted(before, text);
    const now = performance.now();
    // Words still fading keep going, moved along by whatever went in ahead of them; a change
    // that took text out has nothing new to show, so the box is itself again at once.
    if (!put || reducedMotion()) {
      live.current = [];
      if (timer.current) clearTimeout(timer.current);
      setShown(null);
      return;
    }
    const grew = text.length - before.length;
    const cut = put.at + put.text.length - grew;
    live.current = [
      ...live.current
        .filter((w) => now - w.t0 < FADE_MS && (w.end <= put.at || w.start >= cut))
        .map((w) => (w.start >= cut ? { ...w, start: w.start + grew, end: w.end + grew } : w)),
      ...wordsOf(put.text, put.at, now),
    ].sort((x, y) => x.start - y.start);
    const css = getComputedStyle(el);
    const style: CSSProperties = {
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
    for (const k of COPIED) (style as Record<string, string>)[k] = css[k];
    setColour(css.color);
    setShown({ text, words: live.current, style });
    const last = Math.max(...live.current.map((w) => w.t0));
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(
      () => {
        live.current = [];
        setShown(null);
      },
      last - now + FADE_MS + 20,
    );
  }, [text, ref]);

  useLayoutEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const copy = useRef<HTMLDivElement | null>(null);
  // The copy follows the box as it grows to fit a new line, and as it scrolls once it is
  // at its cap: the box is sized after this text is set, so the copy can't be sized once.
  useLayoutEffect(() => {
    const el = ref.current;
    if (!shown || !el || !copy.current) return;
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
  }, [shown, ref]);

  if (!shown) return { overlay: null, boxStyle: undefined };
  const now = performance.now();
  const parts: ReactNode[] = [];
  let at = 0;
  for (const w of shown.words) {
    if (w.start > at) parts.push(shown.text.slice(at, w.start));
    parts.push(
      <span
        key={`${w.start}-${w.t0}`}
        className="box-fade-word"
        // A negative delay picks a word up where it was when the copy redraws mid-fade.
        style={{ animationDelay: `${Math.round(w.t0 - now)}ms`, animationDuration: `${FADE_MS}ms` }}
      >
        {shown.text.slice(w.start, w.end)}
      </span>,
    );
    at = w.end;
  }
  if (at < shown.text.length) parts.push(shown.text.slice(at));
  // A line the text ends on still takes its height, as in the box.
  parts.push("\u200b");
  return {
    overlay: (
      <div ref={copy} className="box-fade" aria-hidden="true" style={shown.style}>
        {parts}
      </div>
    ),
    boxStyle: { color: "transparent", caretColor: colour },
  };
}
