// A progress event carries only the TAIL of a long stream (a briefing writer's thinking can run
// to megabytes), so consecutive tails overlap and, once the stream is longer than the tail, each
// one starts later than the last. Rendering each tail as-is reflows the whole box on every frame.
// This rebuilds the continuous stream on the client by appending only what is new past the
// overlap, so the box grows at its end like any other streamed text.

import { useRef } from "react";

// Enough of the stream's end to find it again in the next tail.
const ANCHOR = 80;

// The tail is a suffix of the stream, so where it overlaps `prev` its whole start must equal the
// end of `prev`, not just the anchor. Checking the full overlap keeps repetitive thinking (the same
// line said twice) from matching a later copy of the anchor and dropping the text between. The
// rebuilt stream is never trimmed from the front: the paced reveal needs it append-only, and it is
// freed when the tool's progress clears.
export function stitchTail(prev: string, tail: string): string {
  if (!prev || !tail) return tail || prev;
  if (tail.startsWith(prev)) return tail;
  const anchor = prev.slice(-ANCHOR);
  for (let at = tail.lastIndexOf(anchor); at >= 0; at = tail.lastIndexOf(anchor, at - 1)) {
    const overlap = tail.slice(0, at + anchor.length);
    if (overlap.length <= prev.length ? prev.endsWith(overlap) : overlap.endsWith(prev)) {
      return prev + tail.slice(overlap.length);
    }
    if (at === 0) break;
  }
  return tail; // no overlap: a gap or a new stream, so start over from this tail
}

export function useStitchedTail(tail: string): string {
  const acc = useRef("");
  const last = useRef("");
  if (tail !== last.current) {
    acc.current = stitchTail(acc.current, tail);
    last.current = tail;
  }
  return acc.current;
}

// The thinking box shows only the stream's end. Cutting it to a fixed length on every frame moves
// its start each frame and rewraps every line, which is the jitter stitching removes. Instead the
// cut moves rarely: only once the shown text outgrows MAX, back to about MIN, at a line break.
const WINDOW_MIN = 6000;
const WINDOW_MAX = 8000;

export function windowStart(text: string, start: number): number {
  if (start > text.length) return 0;
  if (text.length - start <= WINDOW_MAX) return start;
  const cut = text.length - WINDOW_MIN;
  const nl = text.indexOf("\n", cut);
  return nl >= 0 && nl - cut < WINDOW_MAX - WINDOW_MIN ? nl + 1 : cut;
}

export function useTailWindow(text: string): string {
  const start = useRef(0);
  start.current = windowStart(text, start.current);
  return text.slice(start.current);
}
