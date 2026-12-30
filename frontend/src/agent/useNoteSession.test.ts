// The note -> conversation hop, and the state it used to throw away.
//
// `GET /notes/{id}/thread` has always returned the thread's state; the hook returned only
// the session id, so Entry showed "No conversation yet — the box reads a note once it has
// indexed it" for the whole of the first pass, while the pass was running. The owner
// reported it as "when first analyzing the note, I can't see the thinking trace". These
// cases pin the two states that are not "settled", because they are the ones the surface
// was blind to.

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { NoteThreadOut } from "../api/client";
import type { RunAnnouncement } from "./types";
import { useNoteSession } from "./useNoteSession";

let moved = 0;

/** A thread reading. `updated_at` advances on every build, because the server bumps it on
 * every state change — a fixture that held it still would let a stale-stamp bug pass. */
function thread(state: string): NoteThreadOut {
  moved += 1;
  return {
    session_id: "s1",
    agent: "note_ingest",
    state,
    updated_at: new Date(Date.UTC(2026, 8, 15, 0, 0, moved)).toISOString(),
  };
}

/** The run announcements a test sends by hand: the chat's turns starting and ending. */
function announcer() {
  const waiting: ((ev: IteratorResult<RunAnnouncement>) => void)[] = [];
  const queued: IteratorResult<RunAnnouncement>[] = [];
  const opened = { count: 0 };
  const push = (ev: IteratorResult<RunAnnouncement>): void => {
    const next = waiting.shift();
    if (next) next(ev);
    else queued.push(ev);
  };
  const events = (signal?: AbortSignal): AsyncIterable<RunAnnouncement> => {
    opened.count += 1;
    signal?.addEventListener("abort", () => push({ done: true, value: undefined }));
    return {
      [Symbol.asyncIterator]: () => ({
        next: () =>
          new Promise<IteratorResult<RunAnnouncement>>((resolve) => {
            const ready = queued.shift();
            if (ready) resolve(ready);
            else waiting.push(resolve);
          }),
      }),
    };
  };
  return {
    events,
    opened,
    send: (type: RunAnnouncement["type"], session = "s1") =>
      push({ done: false, value: { type, session_id: session, run_id: "r1" } }),
    drop: () => push({ done: true, value: undefined }),
  };
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("which conversation a note has", () => {
  it("reports a running pass as analyzing, not as 'no conversation'", async () => {
    const lookup = vi.fn(async () => thread("running"));
    const { events } = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, events));
    await waitFor(() => expect(result.current.looked).toBe(true));
    expect(result.current.analysing).toBe(true);
    expect(result.current.sessionId).toBe("s1");
  });

  it("reads the thread when a turn in its chat starts and ends, never on a clock", async () => {
    // The pass streams into the open conversation now (REAL_STREAMING_PLAN.md S5); what this
    // hook still owes the screen is the thread's state, and the announcements carry when it
    // moves. A settled thread is not finished being written to: his reply re-ingests the
    // note, and that re-reading is announced like the first pass.
    let state = "settled";
    const lookup = vi.fn(async () => thread(state));
    const bus = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, bus.events));
    await waitFor(() => expect(result.current.looked).toBe(true));
    const opened = lookup.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(11_000);
    });
    expect(lookup).toHaveBeenCalledTimes(opened);

    state = "running";
    await act(async () => bus.send("run_started"));
    await waitFor(() => expect(result.current.analysing).toBe(true));
    const during = result.current.movedAt;

    state = "settled";
    await act(async () => bus.send("run_ended"));
    await waitFor(() => expect(result.current.analysing).toBe(false));
    expect(result.current.movedAt).not.toBe(during);
  });

  it("checks a running pass's state now and then, for an end nothing announces", async () => {
    // A killed worker's pass is reclaimed with no turn to say so.
    let state = "running";
    const lookup = vi.fn(async () => thread(state));
    const { events } = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, events));
    await waitFor(() => expect(result.current.analysing).toBe(true));
    state = "failed";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_100);
    });
    await waitFor(() => expect(result.current.analysing).toBe(false));
  });

  it("ignores another chat's turns", async () => {
    const lookup = vi.fn(async () => thread("settled"));
    const bus = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, bus.events));
    await waitFor(() => expect(result.current.looked).toBe(true));
    const opened = lookup.mock.calls.length;
    await act(async () => bus.send("run_started", "someone-else"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(lookup).toHaveBeenCalledTimes(opened);
  });

  it("catches up once the announcements come back after a drop", async () => {
    const lookup = vi.fn(async () => thread("settled"));
    const bus = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, bus.events));
    await waitFor(() => expect(result.current.looked).toBe(true));
    const before = lookup.mock.calls.length;
    await act(async () => bus.drop());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_100);
    });
    expect(bus.opened.count).toBe(2);
    expect(lookup.mock.calls.length).toBeGreaterThan(before);
  });

  it("watches a note that has no thread YET — the half he sees first", async () => {
    // He writes a note and looks at it. The conversation does not exist until the note is
    // ingested, so without this the screen settles on "no conversation" and stays there
    // until he navigates away and back.
    let found: NoteThreadOut | null = null;
    const lookup = vi.fn(async () => found);
    const { events } = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, events));
    await waitFor(() => expect(result.current.pending).toBe(true));

    found = thread("running");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_100);
    });
    await waitFor(() => expect(result.current.analysing).toBe(true));
  });

  it("a dropped request does not unsay what it knows", async () => {
    // The regression this hook shipped and a review caught: the failure arm blanked
    // every field, so `analysing` went false and the screen fell back to "No
    // conversation yet" over a LIVE thread.
    let fail = false;
    const lookup = vi.fn(async () => {
      if (fail) throw new Error("radio dropped");
      return thread("running");
    });
    const bus = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, bus.events));
    await waitFor(() => expect(result.current.analysing).toBe(true));

    fail = true;
    await act(async () => bus.send("run_started"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(result.current.analysing).toBe(true);
    expect(result.current.sessionId).toBe("s1");
  });

  it("gives up watching a note whose thread never arrives", async () => {
    // A note can legitimately never get one — the worker quiesced by Ops → Update, a
    // dropped `note.ingested` — and an unbounded watch polls it every two seconds for as
    // long as the screen is open.
    const lookup = vi.fn(async () => null);
    const { events } = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, events));
    await waitFor(() => expect(result.current.pending).toBe(true));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(130_000);
    });
    const spent = lookup.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(lookup).toHaveBeenCalledTimes(spent);
  });

  it("a failed lookup never claims a pass is running", async () => {
    // A spinner that resolves only when the server recovers is worse than the plain
    // "no conversation" this degrades to.
    const lookup = vi.fn(async () => {
      throw new Error("offline");
    });
    const { events } = announcer();
    const { result } = renderHook(() => useNoteSession("n1", lookup, events));
    await waitFor(() => expect(result.current.looked).toBe(true));
    expect(result.current.analysing).toBe(false);
    expect(result.current.sessionId).toBeNull();
  });

  it("blanks between notes, so one note's answer is never read as another's", async () => {
    const lookup = vi.fn(async (id: string) =>
      id === "n1" ? thread("settled") : thread("running"),
    );
    const { events } = announcer();
    const { result, rerender } = renderHook(({ id }) => useNoteSession(id, lookup, events), {
      initialProps: { id: "n1" },
    });
    await waitFor(() => expect(result.current.sessionId).toBe("s1"));
    rerender({ id: "n2" });
    await waitFor(() => expect(result.current.analysing).toBe(true));
  });
});
