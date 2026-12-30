// What each running model call is writing, as the model writes it (REAL_STREAMING_PLAN.md
// S5). The row's `live_text` was narrated every two seconds and the line glided over the
// gap; now the router streams each call's words through the live hub, and every Vitals line
// on screen follows one shared stream: the list, a call's page and a turn's peek.

import { useSyncExternalStore } from "react";

import { type CallLiveFrame, api } from "../api/client";

/** The most of a call's words kept: a line, or four wrapped lines on a tablet. */
export const TAIL = 2000;
/** The most calls remembered; settled ones go first. */
const KEEP = 200;
/** How long a dropped stream waits before it opens again, doubling to the ceiling. */
const RETRY_MS = 1000;
const RETRY_MAX_MS = 10_000;

export interface LiveCall {
  turn: string;
  /** The newest of what the call wrote, at most TAIL. */
  text: string;
  /** How much the call has written in all, in UTF-16 units: the fade counts from it. */
  written: number;
  done: boolean;
}

export type LiveCalls = ReadonlyMap<string, LiveCall>;

/** `calls` with one more frame in it. A slice the map already holds (a replay overlapping
 *  the stream) adds nothing; one past a gap starts the tail again from itself. */
export function foldCall(calls: LiveCalls, frame: CallLiveFrame): LiveCalls {
  const was = calls.get(frame.call);
  const entry: LiveCall = was ?? { turn: frame.turn, text: "", written: 0, done: false };
  let next: LiveCall;
  if (frame.type === "end") {
    if (entry.done) return calls;
    next = { ...entry, done: true };
  } else {
    const end = frame.offset + frame.text.length;
    if (end <= entry.written) return calls;
    const added =
      frame.offset > entry.written ? frame.text : frame.text.slice(entry.written - frame.offset);
    const text = frame.offset > entry.written ? added : entry.text + added;
    next = { ...entry, text: text.slice(-TAIL), written: end };
  }
  const out = new Map(calls);
  out.delete(frame.call);
  out.set(frame.call, next);
  for (const [id, call] of out) {
    if (out.size <= KEEP) break;
    if (call.done || out.size > KEEP * 2) out.delete(id);
  }
  return out;
}

type Open = (signal: AbortSignal) => AsyncIterable<CallLiveFrame>;

/** One stream for every line on the page, open while anything watches it. */
export class CallsLiveStore {
  private calls: LiveCalls = new Map();
  private readonly listeners = new Set<() => void>();
  private controller: AbortController | null = null;
  private retry: ReturnType<typeof setTimeout> | undefined;

  constructor(private readonly open: Open = (signal) => api.opsVitalsCallsLive(signal)) {}

  snapshot = (): LiveCalls => this.calls;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    if (this.listeners.size === 1) this.start();
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0) this.stop();
    };
  };

  private start(): void {
    const controller = new AbortController();
    this.controller = controller;
    let wait = RETRY_MS;
    const run = async (): Promise<void> => {
      try {
        for await (const frame of this.open(controller.signal)) {
          wait = RETRY_MS;
          const next = foldCall(this.calls, frame);
          if (next === this.calls) continue;
          this.calls = next;
          for (const listener of this.listeners) listener();
        }
      } catch {
        // Dropped or refused: open it again below. Nothing falls back to a read.
      }
      if (controller.signal.aborted) return;
      this.retry = setTimeout(() => void run(), wait);
      wait = Math.min(wait * 2, RETRY_MAX_MS);
    };
    void run();
  }

  private stop(): void {
    // Nobody is watching, so what it heard goes stale; the next open is replayed the hub's
    // newest words of every running call.
    this.calls = new Map();
    this.controller?.abort();
    this.controller = null;
    if (this.retry !== undefined) clearTimeout(this.retry);
    this.retry = undefined;
  }
}

const shared = new CallsLiveStore();

/** Every running call's words the page has heard, kept current. */
export function useLiveCalls(store: CallsLiveStore = shared): LiveCalls {
  return useSyncExternalStore(store.subscribe, store.snapshot, store.snapshot);
}
