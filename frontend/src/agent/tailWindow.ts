import { useRef } from "react";

// The thinking box shows only the stream's end. Cutting it to a fixed length on every frame moves
// its start each frame and rewraps every line, which reads as jitter. Instead the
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
