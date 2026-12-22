// A log read by polling lands a few seconds of output at once (the Ops update log, read every
// 3 s), so even with the chat's word fade (`streamFade.ts`) it read as sporadic blocks (owner
// 2026-12-22: "use the same streaming mechanism as agent chat ... not sporadic"). This lets out
// what has arrived a word at a time over about the wait for the next read, so the log streams
// like a reply: the fade and the foot follow then see small, steady deltas. Text already there
// when first seen, and text that starts over, shows whole; only growth is paced.
//
// The pace aims to empty the backlog a little after the next read lands rather than just as it
// does, so a late read never leaves the log standing still: the backlog it carries settles at a
// fraction of one read, and the rate follows the stream.

import { useEffect, useRef, useState } from "react";
import { fadeSupported } from "./streamFade";

// Least time between two let-outs: about the chat's own delta rate.
const STEP_MS = 40;
// A backlog past this is not worth replaying a word at a time (the app back from the
// background with a minute of build output): all but this much shows at once.
const MAX_BACKLOG = 4000;

export interface Pace {
  /** Characters of the target let out so far, to the part of one. */
  shown: number;
  /** Characters a millisecond, set when text arrives so the backlog drains over `spanMs`. */
  rate: number;
}

/** The pace once the target has grown to `length` characters. */
export function paceArrive(p: Pace, length: number, spanMs: number): Pace {
  const shown = Math.max(p.shown, length - MAX_BACKLOG);
  return { shown, rate: Math.max(0, length - shown) / spanMs };
}

/** Where to cut `text` once `shown` characters are let out: at the end of the word the pace
 *  has reached, so a word is never shown half-written. */
export function paceCut(text: string, shown: number): number {
  const at = Math.floor(shown);
  if (at >= text.length) return text.length;
  if (at <= 0) return 0;
  // Right after a space or a line break the next word has not started: the cut stays put.
  if (/\s/.test(text.charAt(at - 1))) return at;
  const m = /\s/.exec(text.slice(at));
  return m ? at + m.index : text.length;
}

/** The part of `target` to show: all of it at once where the fade does not run (a test DOM,
 *  reduced motion), otherwise its growth let out over about `spanMs`. */
export function usePacedText(target: string, spanMs: number): string {
  const pace = useRef<Pace>({ shown: target.length, rate: 0 });
  const prev = useRef(target);
  // Only re-renders: what shows is read off the pace.
  const [, setFrame] = useState(0);
  if (target !== prev.current) {
    pace.current =
      prev.current !== "" && target.startsWith(prev.current)
        ? paceArrive(pace.current, target.length, spanMs)
        : // The first read (an update found running on open), a new run, or a read that did
          // not join the last: nothing to replay.
          { shown: target.length, rate: 0 };
    prev.current = target;
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: `target` marks each arrival; the loop reads the pace
  useEffect(() => {
    if (!fadeSupported()) return;
    let raf: number | null = null;
    let last = performance.now();
    let committed = last;
    const tick = (now: number) => {
      const p = pace.current;
      const end = prev.current.length;
      // A frame's stamp can predate the effect's own clock read.
      p.shown = Math.min(end, p.shown + p.rate * Math.max(0, now - last));
      last = now;
      const done = p.shown >= end;
      if (done || now - committed >= STEP_MS) {
        committed = now;
        setFrame((f) => f + 1);
      }
      raf = done ? null : requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => {
      if (raf !== null) cancelAnimationFrame(raf);
    };
  }, [target]);

  return fadeSupported() ? target.slice(0, paceCut(target, pace.current.shown)) : target;
}
