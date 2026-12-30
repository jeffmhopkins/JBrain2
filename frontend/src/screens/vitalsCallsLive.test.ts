import { describe, expect, it, vi } from "vitest";

import type { CallLiveFrame } from "../api/client";
import { CallsLiveStore, type LiveCalls, TAIL, foldCall } from "./vitalsCallsLive";

const CALL = "c1";

function delta(offset: number, text: string, call = CALL): CallLiveFrame {
  return { type: "delta", call, turn: "t1", offset, text };
}

function fold(...frames: CallLiveFrame[]): LiveCalls {
  return frames.reduce<LiveCalls>((calls, frame) => foldCall(calls, frame), new Map());
}

describe("a running call's words off the live stream", () => {
  it("adds each slice in order and counts what was written", () => {
    const calls = fold(delta(0, "Let me "), delta(7, "look"));
    expect(calls.get(CALL)).toEqual({ turn: "t1", text: "Let me look", written: 11, done: false });
  });

  it("adds nothing for a slice it already holds, and only the new part of an overlap", () => {
    const once = fold(delta(0, "Let me "), delta(7, "look"));
    expect(foldCall(once, delta(0, "Let me "))).toBe(once);
    const overlap = foldCall(once, delta(7, "look at it"));
    expect(overlap.get(CALL)?.text).toBe("Let me look at it");
  });

  it("starts again from a slice past a gap, as a replay that kept only the newest does", () => {
    const calls = fold(delta(0, "old"), delta(500, "newest words"));
    expect(calls.get(CALL)).toMatchObject({ text: "newest words", written: 512 });
  });

  it("keeps only the tail, and marks the call done when it settles", () => {
    const long = "x".repeat(TAIL + 50);
    const calls = fold(delta(0, long), { ...delta(0, ""), type: "end" });
    expect(calls.get(CALL)?.text).toHaveLength(TAIL);
    expect(calls.get(CALL)?.done).toBe(true);
  });
});

describe("the shared stream", () => {
  it("opens with the first watcher, tells each frame, and closes with the last", async () => {
    let signal: AbortSignal | undefined;
    const open = vi.fn((s: AbortSignal) => {
      signal = s;
      return (async function* () {
        yield delta(0, "hi");
        await new Promise((resolve) => s.addEventListener("abort", resolve));
      })();
    });
    const store = new CallsLiveStore(open);
    const heard = vi.fn();
    const leave = store.subscribe(heard);
    await vi.waitFor(() => expect(heard).toHaveBeenCalled());
    expect(store.snapshot().get(CALL)?.text).toBe("hi");
    const leaveToo = store.subscribe(() => {});
    expect(open).toHaveBeenCalledTimes(1);
    leave();
    expect(signal?.aborted).toBe(false);
    leaveToo();
    expect(signal?.aborted).toBe(true);
  });
});
