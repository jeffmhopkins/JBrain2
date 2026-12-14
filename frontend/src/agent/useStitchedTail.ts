// A progress event carries only the TAIL of a long stream (a briefing writer's thinking can run
// to megabytes), so consecutive tails overlap and, once the stream is longer than the tail, each
// one starts later than the last. Rendering each tail as-is reflows the whole box on every frame.
// This rebuilds the continuous stream on the client by appending only what is new past the
// overlap, so the box grows at its end like any other streamed text.

import { useRef } from "react";

// Enough of the stream's end to find it again in the next tail without false matches.
const ANCHOR = 80;
// The rebuilt stream is kept to this many characters; the box shows the end of it.
const KEEP = 200_000;

export function stitchTail(prev: string, tail: string): string {
  if (!prev || !tail) return tail || prev;
  if (tail.startsWith(prev)) return tail;
  const anchor = prev.slice(-ANCHOR);
  const at = tail.lastIndexOf(anchor);
  if (at < 0) return tail; // no overlap: a gap or a new stream, so start over from this tail
  const next = prev + tail.slice(at + anchor.length);
  return next.length > KEEP ? next.slice(-KEEP) : next;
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
