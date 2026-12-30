// The meal estimate's reasoning, live (FOOD_TRACKER_PLAN.md F8b). The worker publishes each
// slice of its account as the model writes it and the box streams them here, the way a chat
// turn streams. The stream is the only live view (DEVELOPMENT.md rule 4): the stored account is
// read when the stream opens and once the estimate ends, and a poll that brings a longer one in
// between is not shown, since that would put the chunked path back under a dropped stream. A
// dropped stream reconnects and is sent the snapshot and the hub's recent slices again.
//
// A slice that starts past what the sheet holds is kept aside (`ahead`) rather than dropped, and
// joins on as soon as the snapshot or a replayed slice reaches its offset. Offsets are UTF-16 units, which is what
// a JavaScript string's length counts, so the box counts them the same way.

import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { MealLiveEvent } from "./types";

// How long a stream that dropped or had no feed waits before it tries again.
export const RETRY_MS = 3000;

export interface Span {
  offset: number;
  text: string;
}

export interface LiveText {
  run: number | null;
  /** The account from its start, as far as it is known without a hole. */
  text: string;
  /** Text past a hole, waiting for what comes before it. */
  ahead: Span | null;
}

export const EMPTY_LIVE: LiveText = { run: null, text: "", ahead: null };

/** `text` with `span` laid on at its offset, when the two touch and the span adds to it. */
function join(text: string, span: Span): string | null {
  if (span.offset > text.length) return null;
  const end = span.offset + span.text.length;
  return end > text.length ? text.slice(0, span.offset) + span.text : text;
}

/** Take in whatever `ahead` the known text now reaches. */
function settle(state: LiveText): LiveText {
  if (!state.ahead) return state;
  const joined = join(state.text, state.ahead);
  return joined === null ? state : { run: state.run, text: joined, ahead: null };
}

/** Fold one frame into what the stream has shown. A repeat changes nothing; a slice past a hole
 *  waits in `ahead`; a snapshot of another run starts over. */
export function foldLive(state: LiveText, event: MealLiveEvent): LiveText {
  if (event.type === "snapshot") {
    if (event.run !== state.run) return { run: event.run, text: event.text, ahead: null };
    if (event.text.length <= state.text.length) return state;
    return settle({ ...state, text: event.text });
  }
  if (event.type !== "delta") return state;
  if (state.run !== null && event.run !== state.run) return state;
  const span = { offset: event.offset, text: event.text };
  const joined = join(state.text, span);
  if (joined !== null) {
    return joined === state.text ? state : settle({ ...state, text: joined });
  }
  const ahead = state.ahead;
  if (ahead && span.offset >= ahead.offset) {
    const grown = join(ahead.text, { offset: span.offset - ahead.offset, text: span.text });
    if (grown !== null) {
      return grown === ahead.text
        ? state
        : { ...state, ahead: { offset: ahead.offset, text: grown } };
    }
  }
  return { ...state, ahead: span };
}

/** What the sheet shows: the account as stored when the stream opened (`opened`) until the
 *  stream's own snapshot arrives, then the stream alone while it is on the meal's estimate
 *  (`storedRun`). The snapshot is the stored account read as the stream opened, so `opened`,
 *  which can be an earlier run's account carried from the day list, never outranks it. */
export function shownText(opened: string, storedRun: number | null, live: LiveText): string {
  if (live.run === null || (storedRun !== null && live.run !== storedRun)) return opened;
  return live.ahead ? (join(live.text, live.ahead) ?? live.text) : live.text;
}

/** The estimate's account while `estimating`, as fresh as the live stream allows. */
export function useMealLive(
  mealId: string,
  estimating: boolean,
  stored: string,
  storedRun: number | null,
): string {
  const [live, setLive] = useState<{ mealId: string; text: LiveText; opened: string }>({
    mealId,
    text: EMPTY_LIVE,
    opened: stored,
  });
  // The open stream's run and whether it ended: a poll that brings a run the stream has already
  // resynced to must not reopen it, which would blank the sheet and replay what it showed.
  const open = useRef<{ run: number | null; ended: boolean }>({ run: null, ended: false });
  const [epoch, setEpoch] = useState(0);
  useEffect(() => {
    if (storedRun === null) return;
    const now = open.current;
    if (now.ended || (now.run !== null && now.run !== storedRun)) setEpoch((e) => e + 1);
  }, [storedRun]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new epoch reopens the stream.
  useEffect(() => {
    // A new meal, the same one estimating again, or a new run of it (a stream that already
    // ended does not restart by itself) starts from nothing: what an earlier stream held
    // belongs to an estimate that is over.
    setLive({ mealId, text: EMPTY_LIVE, opened: stored });
    open.current = { run: null, ended: false };
    if (!estimating) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let state = EMPTY_LIVE;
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
          open.current = { run: state.run, ended: false };
          setLive((prev) => ({ mealId, text: state, opened: prev.opened }));
        }
      } catch {
        // a dropped stream is retried below, and its snapshot carries on from where it stood
      }
      if (abort.signal.aborted) return;
      if (ended) open.current = { run: state.run, ended: true };
      else timer = setTimeout(() => void run(), RETRY_MS);
    };
    void run();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [mealId, estimating, epoch]);
  if (!estimating || live.mealId !== mealId) return stored;
  return shownText(live.opened, storedRun, live.text);
}
