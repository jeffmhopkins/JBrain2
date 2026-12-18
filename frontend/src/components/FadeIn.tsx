// A block that arrives whole into a live stream (a game's new line) fades in with the same
// word fade as streamed text (`streamFade.ts`). `display: contents`, so it adds no box.
import { type ReactNode, useRef } from "react";
import { useStreamFade } from "../streamFade";

export function FadeIn({ fresh, children }: { fresh: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useStreamFade(ref, fresh, null);
  return (
    <div ref={ref} style={{ display: "contents" }}>
      {children}
    </div>
  );
}

/** Where a live list's lines start being new: its length when first seen with lines in it. A
 *  transcript read back on open shows whole; only what lands after that fades in. */
export function useFreshFrom(length: number): number {
  const from = useRef<number | null>(null);
  if (from.current === null && length > 0) from.current = length;
  return from.current ?? 0;
}
