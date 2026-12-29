// The meal estimate's reasoning, live (FOOD_TRACKER_PLAN.md F8b). The worker publishes each
// slice of its account as the model writes it and the box streams them here, the way a chat
// turn streams; the sheet's 2 s poll of the stored account stays underneath, so a dropped
// stream costs only smoothness, and the poll fills any gap the stream left.

import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { MealLiveEvent } from "./types";

// How long a stream that dropped or had no feed waits before it tries again; the poll covers it.
export const RETRY_MS = 3000;

export interface LiveText {
  run: number | null;
  text: string;
}

/** Fold one frame into what the stream has shown. A slice that only repeats text already held
 *  changes nothing; one that starts past the end is a gap and waits for the stored account. */
export function foldLive(state: LiveText, event: MealLiveEvent): LiveText {
  if (event.type === "snapshot") {
    if (event.run === state.run && state.text.length > event.text.length) return state;
    return { run: event.run, text: event.text };
  }
  if (event.type !== "delta") return state;
  if (state.run !== null && event.run !== null && event.run !== state.run) return state;
  const end = event.offset + event.text.length;
  if (end <= state.text.length || event.offset > state.text.length) return state;
  return { run: state.run, text: state.text.slice(0, event.offset) + event.text };
}

/** What the sheet shows: the stored account (the record) unless the stream is ahead of it on the
 *  same words. */
export function shownText(stored: string, live: string): string {
  return live.length > stored.length && live.startsWith(stored) ? live : stored;
}

/** The estimate's account while `estimating`, as fresh as the live stream allows. */
export function useMealLive(mealId: string, estimating: boolean, stored: string): string {
  const [live, setLive] = useState<LiveText>({ run: null, text: "" });
  useEffect(() => {
    if (!estimating) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let state: LiveText = { run: null, text: "" };
    const run = async () => {
      let ended = false;
      try {
        for await (const event of api.foodMealLive(mealId, abort.signal)) {
          if (event.type === "end") {
            ended = true;
            break;
          }
          if (event.type === "unavailable") break;
          state = foldLive(state, event);
          setLive(state);
        }
      } catch {
        // a dropped stream is retried below; the poll carries the sheet meanwhile
      }
      if (!ended && !abort.signal.aborted) timer = setTimeout(() => void run(), RETRY_MS);
    };
    void run();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [mealId, estimating]);
  return estimating ? shownText(stored, live.text) : stored;
}
