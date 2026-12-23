import { useRef } from "react";

import type { ModelLoad } from "../api/client";
import type { TranscriptMessage } from "./transcript";

/** How much the live turn has written, as one comparable mark, or null with no turn
 * streaming. Lengths only: a prompt read is over once any of them grows. */
export function writtenMark(messages: TranscriptMessage[]): string | null {
  const last = messages[messages.length - 1];
  if (!last || last.role !== "assistant" || !last.streaming) return null;
  return [
    last.text.length,
    last.reasoning.length,
    last.tools.length,
    last.draftCall?.typed ?? 0,
  ].join("|");
}

/** A chat's own prompt read, closed the moment its turn writes anything after the read
 * showed. The box settles the read at the first token, but the PWA hears that on the next
 * vitals frame, and the bar sat at 80% over a streaming answer until it did (owner,
 * 2026-12-23). The turn's own stream is the faster witness. A read is told apart from the
 * next round's by its start, so a tool loop's next read shows afresh. */
export function useReadUntilWritten(
  load: ModelLoad | null,
  messages: TranscriptMessage[],
): ModelLoad | null {
  // `closed` holds per read: the turn settling (no mark) before the box's report catches up
  // must not bring a finished read back.
  const seen = useRef<{ at: number; mark: string | null; closed: boolean } | null>(null);
  if (!load || load.kind !== "prefill") {
    seen.current = null;
    return load;
  }
  const mark = writtenMark(messages);
  const prior = seen.current;
  if (prior === null || prior.at !== load.at_ms) {
    seen.current = { at: load.at_ms, mark, closed: false };
    return load;
  }
  if (prior.closed) return null;
  if (mark === null || prior.mark === null) {
    // No live turn to measure against (not started yet, or reattaching): what it holds once
    // it is back came before now, so it is the baseline.
    prior.mark = mark;
    return load;
  }
  if (mark !== prior.mark) {
    prior.closed = true;
    return null;
  }
  return load;
}
