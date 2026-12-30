// A running card scan's thinking, live (REAL_STREAMING_PLAN.md S4). The worker publishes each
// step's thinking as the model writes it and the box streams the slices here. The stack's poll
// still brings the steps, their titles and their states, but never a running step's thinking:
// that comes from this stream alone (DEVELOPMENT.md rule 4), and the stored thinking is shown
// once the step is done.

import { useEffect, useState } from "react";
import { type CardLiveEvent, api } from "../api/client";

// How long a stream that dropped or had no feed waits before it tries again.
export const RETRY_MS = 3000;

export interface StepText {
  /** Where `text` starts in the step's thinking: past 0 when the box replayed only its end. */
  from: number;
  text: string;
}

export interface ScanLive {
  run: number | null;
  steps: ReadonlyMap<number, StepText>;
}

export const EMPTY_SCAN: ScanLive = { run: null, steps: new Map() };

/** Fold one frame in. A repeat changes nothing, an overlap adds only what is new, and a slice
 *  past a hole starts the step over from there (a slow screen the box had to skip ahead for). */
export function foldScan(state: ScanLive, event: CardLiveEvent): ScanLive {
  if (event.type !== "delta") return state;
  if (state.run !== null && event.run < state.run) return state;
  const steps = new Map(event.run === state.run ? state.steps : []);
  const had = steps.get(event.step);
  const end = had ? had.from + had.text.length : null;
  if (had && end !== null && event.offset <= end) {
    const fresh = event.text.slice(end - event.offset);
    if (!fresh) return state;
    steps.set(event.step, { from: had.from, text: had.text + fresh });
  } else {
    steps.set(event.step, { from: event.offset, text: event.text });
  }
  return { run: event.run, steps };
}

/** What a running step shows: its streamed thinking, marked where the start was cut. */
export function shownStep(live: StepText | undefined): string {
  if (!live) return "";
  return live.from > 0 ? `…${live.text}` : live.text;
}

/** The scan's live thinking by step while `scanning`. */
export function useScanLive(stackId: string, scanning: boolean, scanId = ""): ScanLive {
  const [live, setLive] = useState<{ stackId: string; scan: ScanLive }>({
    stackId,
    scan: EMPTY_SCAN,
  });
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new scan reopens the stream.
  useEffect(() => {
    setLive({ stackId, scan: EMPTY_SCAN });
    if (!scanning) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let state = EMPTY_SCAN;
    const run = async () => {
      let ended = false;
      try {
        for await (const event of api.cardStackLive(stackId, abort.signal)) {
          if (event.type === "end") {
            ended = true;
            break;
          }
          if (event.type === "unavailable") break;
          state = foldScan(state, event);
          setLive({ stackId, scan: state });
        }
      } catch {
        // a dropped stream is retried below, and the box replays what it heard of each step
      }
      if (!abort.signal.aborted && !ended) timer = setTimeout(() => void run(), RETRY_MS);
    };
    void run();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [stackId, scanning, scanId]);
  return live.stackId === stackId ? live.scan : EMPTY_SCAN;
}
