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
  const seen = useRef<{ at: number; mark: string | null } | null>(null);
  if (!load || load.kind !== "prefill") {
    seen.current = null;
    return load;
  }
  const mark = writtenMark(messages);
  const prior = seen.current;
  if (prior === null || prior.at !== load.at_ms || prior.mark === null) {
    // First sight of this read, or of the turn that owns it: what is written by now came
    // before it.
    seen.current = { at: load.at_ms, mark };
    return load;
  }
  return mark !== null && mark !== prior.mark ? null : load;
}
