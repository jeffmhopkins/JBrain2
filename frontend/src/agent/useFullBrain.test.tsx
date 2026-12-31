// The in-flight turn is keyed by its own session, so switching chats while a render
// streams — then switching back — must still show the running turn (it isn't in the
// stored transcript yet). Regression guard for "start an image, look at another
// session, come back, the render is gone".

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import type {
  AgentSession,
  ChatEvent,
  ChatRequest,
  RunAnnouncement,
  TranscriptTurn,
} from "./types";
import {
  type FullBrainDeps,
  chatHeadline,
  modeForAgent,
  stepGrowth,
  useFullBrain,
} from "./useFullBrain";

function session(over: Partial<AgentSession> = {}): AgentSession {
  return {
    id: "A",
    title: "A",
    status: "active",
    agent: "curator",
    domain_scopes: ["general"],
    subject_ids: [],
    created_at: "2026-06-01T00:00:00Z",
    last_active_at: "2026-06-01T00:00:00Z",
    ...over,
  };
}

function deps(over: Partial<FullBrainDeps> = {}): FullBrainDeps {
  return {
    listSessions: vi.fn(async () => [
      session({ id: "A", title: "A", last_active_at: "2026-06-02T00:00:00Z" }),
      session({ id: "B", title: "B", last_active_at: "2026-06-01T00:00:00Z" }),
    ]),
    createSession: vi.fn(async () => session({ id: "new" })),
    chat: async function* () {},
    chatResume: async function* () {},
    sessionLiveRun: vi.fn(async () => null),
    getTranscript: vi.fn(async (): Promise<TranscriptTurn[]> => []),
    renameSession: vi.fn(async () => {}),
    deleteSession: vi.fn(async () => {}),
    archiveSession: vi.fn(async () => {}),
    unarchiveSession: vi.fn(async () => {}),
    rescopeSession: vi.fn(async () => {}),
    uploadChatAttachment: vi.fn(async (_s, f: File) => ({
      id: `att-${f.name}`,
      filename: f.name,
      media_type: f.type,
      size_bytes: f.size,
    })),
    getChatCapabilities: vi.fn(async () => ({
      supports_vision: true,
      can_analyze_images: true,
      context_window: 262144,
    })),
    cancelChatRun: vi.fn(async () => {}),
    stopChatHelper: vi.fn(async () => {}),
    ...over,
  };
}

function liveProgress(ms: { tools: { progress?: { step: number } }[] }[]): number | undefined {
  // The image-progress step on the last (assistant) bubble's generate_image tool.
  return ms.at(-1)?.tools.at(-1)?.progress?.step;
}

describe("useFullBrain — a turn stays attached to its own chat", () => {
  afterEach(() => vi.restoreAllMocks());

  it("keeps the in-flight render when switching chats away and back", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    // A render that streams progress, then HOLDS in flight until released.
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "tool_call", id: "c1", name: "generate_image", arguments: { prompt: "cat" } };
      yield { type: "tool_progress", tool_call_id: "c1", step: 7, total: 20 };
      await gate;
      yield {
        type: "tool_view",
        tool_call_id: "c1",
        view: { view: "generated_image", surface: "inline", data: { image_id: "img1" }, refs: [] },
      };
      yield { type: "text_delta", text: "here's your cat" };
      yield { type: "done", stop_reason: "end_turn" };
    }

    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));

    // The newest chat (A) auto-opens.
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    // Start the render in A; its progress shows on the live bubble.
    await act(async () => {
      await result.current.send("draw a cat");
    });
    await waitFor(() => expect(liveProgress(result.current.messages)).toBe(7));

    // Look at chat B — A's render must NOT bleed into B's (empty) view.
    act(() => result.current.open(session({ id: "B", title: "B" })));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    expect(liveProgress(result.current.messages)).toBeUndefined();
    expect(result.current.messages).toHaveLength(0);

    // Back to A — the still-running render is right where we left it.
    act(() => result.current.open(session({ id: "A", title: "A" })));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(liveProgress(result.current.messages)).toBe(7);
    expect(result.current.messages.at(-1)?.streaming).toBe(true);

    // Finish the render — the final image and reply land on A.
    await act(async () => {
      release();
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.messages.at(-1)?.streaming).toBe(false));
    expect(result.current.messages.at(-1)?.views.some((v) => v.view === "generated_image")).toBe(
      true,
    );
    expect(result.current.messages.at(-1)?.text).toContain("here's your cat");
  });

  it("opens the chat panel on Settings, and another chat's panel back on Artifacts", async () => {
    const { result } = renderHook(() => useFullBrain("fullbrain", deps()));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.chatTab).toBe("artifacts");

    act(() => result.current.openChatSettings());
    expect(result.current.panel).toBe("artifacts");
    expect(result.current.chatTab).toBe("settings");

    act(() => result.current.open(session({ id: "B", title: "B" })));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    expect(result.current.chatTab).toBe("artifacts");
  });

  it("exposes activeTurns — rendering while an image tool runs, cleared when idle", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "tool_call", id: "c1", name: "generate_image", arguments: {} };
      yield { type: "tool_progress", tool_call_id: "c1", step: 3, total: 20 };
      await gate;
      yield { type: "text_delta", text: "done" };
      yield { type: "done", stop_reason: "end_turn" };
    }

    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.activeTurns).toEqual([]);

    await act(async () => {
      await result.current.send("draw");
    });
    // The running image tool reads as a render, scoped to its chat.
    await waitFor(() => expect(result.current.activeTurns[0]?.kind).toBe("rendering"));
    expect(result.current.activeTurns[0]?.sessionId).toBe("A");

    await act(async () => {
      release();
      await Promise.resolve();
    });
    // Settled → no live turn.
    await waitFor(() => expect(result.current.activeTurns).toEqual([]));
  });

  it("resumes the live stream on a drop instead of falling back to the transcript", async () => {
    // The reconnect path: the stream drops mid-turn, the client reconnects (chatResume)
    // and folds the live tail onto the partial — no transcript recovery needed.
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "text_delta", text: "partial " };
      throw new Error("network drop");
    }
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "and the rest" };
      yield { type: "done", stop_reason: "end_turn" };
    });

    const d = deps({ chat, chatResume });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    await act(async () => {
      await result.current.send("go");
    });
    // The resumed tail continues the same bubble, and the turn settles live.
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("partial and the rest"));
    expect(result.current.messages.at(-1)?.streaming).toBe(false);
    // It reconnected from the count of server frames already folded — the synthetic `run`
    // event isn't a server frame, so only the one text_delta counts (after=1).
    expect(chatResume).toHaveBeenCalledWith("r1", 1, expect.anything());
  });

  it("reattaches to a still-running detached turn after a reload", async () => {
    // The rejoin bug: a full PWA reload loses the in-memory run handle, so a turn still
    // running server-side would show nothing (the stored transcript has no in-flight turn)
    // and the sub-agent rail would read "done". On open, a session whose last_run_status is
    // "running" is looked up and reattached — the live tail streams back onto a fresh bubble.
    const sessionLiveRun = vi.fn(async () => ({
      runId: "r9",
      snapshot: null,
      frameIndex: 0,
      elapsedMs: 0,
    }));
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "back live" };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const listSessions = vi.fn(async () => [session({ id: "A", last_run_status: "running" })]);
    const d = deps({ sessionLiveRun, chatResume, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    // The live run is discovered and its stream resumed onto a fresh bubble, which settles.
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("back live"));
    expect(sessionLiveRun).toHaveBeenCalledWith("A");
    // No snapshot → seed an empty bubble and resume from frame 0.
    expect(chatResume).toHaveBeenCalledWith("r9", 0, expect.anything());
    expect(result.current.messages.at(-1)?.streaming).toBe(false);
  });

  it("marks a reattached plan step as the plan continuing, snapshot or not", async () => {
    // A plan step starts by itself after the pause between steps; the client finds it through
    // the live-run poll, and the divider must stand above it while it streams, not only once
    // the stored transcript catches up.
    for (const snapshot of [null, { role: "assistant" as const, content: "Step", tools: [] }]) {
      const sessionLiveRun = vi.fn(async () => ({
        runId: "r9",
        snapshot,
        frameIndex: 0,
        elapsedMs: 0,
        continuation: { step: 5, of: 9 },
      }));
      const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
        yield { type: "text_delta", text: " five" };
        yield { type: "done", stop_reason: "end_turn" };
      });
      const listSessions = vi.fn(async () => [session({ id: "A", last_run_status: "running" })]);
      const d = deps({ sessionLiveRun, chatResume, listSessions });
      const { result, unmount } = renderHook(() => useFullBrain("fullbrain", d));
      await waitFor(() => expect(result.current.messages.at(-1)?.text).toMatch(/five$/));
      expect(result.current.messages.at(-1)?.continuation).toEqual({ step: 5, of: 9 });
      unmount();
    }
  });

  it("seeds the reattach bubble from the snapshot and resumes at its frame offset", async () => {
    // The eviction case: a long deep-research turn emitted more frames than the live buffer
    // holds, so a fresh reload can't replay from frame 0 (the card's early frames are gone).
    // The live-run lookup returns a SNAPSHOT of the render so far + the frame offset it
    // reaches; the bubble seeds from the snapshot at once, and the stream resumes AFTER it.
    const snapshot: TranscriptTurn = {
      role: "assistant",
      content: "TTP seizures arise from",
      tools: [{ id: "t1", name: "deep_research", ok: null, sources: [] }],
      reasoning: "planning the fan",
    };
    const sessionLiveRun = vi.fn(async () => ({
      runId: "r9",
      snapshot,
      frameIndex: 48352,
      elapsedMs: 0,
    }));
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: " microthrombi." };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const listSessions = vi.fn(async () => [session({ id: "A", last_run_status: "running" })]);
    const d = deps({ sessionLiveRun, chatResume, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    // The snapshot's card + partial answer show immediately, then the live tail appends —
    // no blank window, no dependence on the evicted early frames.
    await waitFor(() =>
      expect(result.current.messages.at(-1)?.text).toBe("TTP seizures arise from microthrombi."),
    );
    expect(result.current.messages.at(-1)?.tools[0]?.name).toBe("deep_research");
    // The stream resumes at the snapshot's absolute offset, not 0 — no replay, no gap.
    expect(chatResume).toHaveBeenCalledWith("r9", 48352, expect.anything());
    expect(result.current.messages.at(-1)?.streaming).toBe(false);
  });

  it("counts a reattached turn's total from the owner's send, not the reload", async () => {
    // The server says the turn has run 90s; it settles 5s after the reload, so the bubble's
    // total is 95s — the whole turn, not the 5s this client happened to watch.
    let clock = 1_000_000;
    const now = vi.spyOn(Date, "now").mockImplementation(() => clock);
    try {
      const sessionLiveRun = vi.fn(async () => ({
        runId: "r9",
        snapshot: null,
        frameIndex: 0,
        elapsedMs: 90_000,
      }));
      const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
        yield { type: "text_delta", text: "back live" };
        clock += 5_000;
        yield { type: "done", stop_reason: "end_turn" };
      });
      const listSessions = vi.fn(async () => [session({ id: "A", last_run_status: "running" })]);
      const d = deps({ sessionLiveRun, chatResume, listSessions });
      const { result } = renderHook(() => useFullBrain("fullbrain", d));
      await waitFor(() => expect(result.current.messages.at(-1)?.streaming).toBe(false));
      expect(result.current.messages.at(-1)?.elapsedMs).toBe(95_000);
    } finally {
      now.mockRestore();
    }
  });

  it("does not reattach when the session has no live run (stale status)", async () => {
    // last_run_status can lag reality — a crashed/reaped run still reads "running" until the
    // boot reaper closes it. The lookup returns null, so we leave the stored transcript be
    // rather than seeding a phantom streaming bubble.
    const sessionLiveRun = vi.fn(async () => null);
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {});
    const listSessions = vi.fn(async () => [session({ id: "A", last_run_status: "running" })]);
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "hi", tools: [] },
        { role: "assistant", content: "prior answer", tools: [] },
      ],
    );
    const d = deps({ sessionLiveRun, chatResume, listSessions, getTranscript });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("prior answer"));
    expect(sessionLiveRun).toHaveBeenCalledWith("A");
    expect(chatResume).not.toHaveBeenCalled();
    // No streaming bubble was seeded — the chat reads as settled.
    expect(result.current.messages.at(-1)?.streaming).toBe(false);
    expect(result.current.activeTurns).toEqual([]);
  });

  it("reloads the active chat's transcript when the PWA resumes from the background", async () => {
    // The reopen-staleness bug: a plan continuation lands while the PWA is hidden, but the
    // id-keyed transcript reload doesn't re-fire (activeId unchanged, no remount), so the new
    // turn is missing and a stale streaming bubble lingers until the owner switches chats. A
    // visibilitychange handler reconciles the active chat's transcript on resume.
    let turns: TranscriptTurn[] = [
      { role: "user", content: "make a plan", tools: [] },
      { role: "assistant", content: "plan ready", tools: [] },
    ];
    const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => turns);
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ getTranscript, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages.length).toBe(2));

    // A continuation step lands while hidden — the settled transcript now has a third turn.
    turns = [...turns, { role: "assistant", content: "Step 1 done", tools: [] }];
    act(() => {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    // On resume the handler refetches, so the missing turn appears without a chat switch.
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("Step 1 done"));
    expect(result.current.messages.length).toBe(3);
  });

  it("opens a long chat at once from this device's copy, then shows the box's", async () => {
    let answer: (t: TranscriptTurn[]) => void = () => {};
    const getTranscript = vi.fn(
      () =>
        new Promise<TranscriptTurn[]>((resolve) => {
          answer = resolve;
        }),
    );
    const cachedTranscript = vi.fn(
      async (): Promise<TranscriptTurn[] | null> => [
        { role: "user", content: "kept question", tools: [] },
        { role: "assistant", content: "kept answer", tools: [] },
      ],
    );
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ getTranscript, cachedTranscript, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    // The box hasn't answered yet: the saved copy is on screen.
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("kept answer"));
    act(() =>
      answer([
        { role: "user", content: "kept question", tools: [] },
        { role: "assistant", content: "kept answer", tools: [] },
        { role: "assistant", content: "new since", tools: [] },
      ]),
    );
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("new since"));
  });

  it("a send while the saved copy shows waits for the box and builds on its history", async () => {
    let answer: (t: TranscriptTurn[]) => void = () => {};
    const getTranscript = vi.fn(
      () =>
        new Promise<TranscriptTurn[]>((resolve) => {
          answer = resolve;
        }),
    );
    const cachedTranscript = vi.fn(
      async (): Promise<TranscriptTurn[] | null> => [
        { role: "user", content: "old question", tools: [] },
      ],
    );
    const bodies: { history?: unknown[] }[] = [];
    async function* chat(body: { history?: unknown[] }): AsyncGenerator<ChatEvent> {
      bodies.push(body);
      yield { type: "run", run_id: "r1" };
      yield { type: "done" } as ChatEvent;
    }
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ getTranscript, cachedTranscript, listSessions, chat: chat as never });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("old question"));
    let sent: Promise<boolean> = Promise.resolve(false);
    act(() => {
      sent = result.current.send("next");
    });
    await act(async () =>
      answer([
        { role: "user", content: "old question", tools: [] },
        { role: "assistant", content: "answer the copy lacked", tools: [] },
      ]),
    );
    await act(async () => {
      await sent;
    });
    expect(bodies[0]?.history).toHaveLength(2);
  });

  it("a send while the box has not answered yet stays in the box with a reason", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const getTranscript = vi.fn(() => new Promise<TranscriptTurn[]>(() => {}));
      const cachedTranscript = vi.fn(
        async (): Promise<TranscriptTurn[] | null> => [
          { role: "user", content: "old question", tools: [] },
        ],
      );
      const chat = vi.fn();
      const listSessions = vi.fn(async () => [session({ id: "A" })]);
      const d = deps({ getTranscript, cachedTranscript, listSessions, chat: chat as never });
      const { result } = renderHook(() => useFullBrain("fullbrain", d));
      await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("old question"));
      let sent: Promise<boolean> = Promise.resolve(true);
      act(() => {
        sent = result.current.send("next");
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3100);
      });
      expect(await sent).toBe(false);
      expect(chat).not.toHaveBeenCalled();
      expect(result.current.refusal).toMatch(/hasn't loaded/);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a failed open read is asked again by the next send, which then goes", async () => {
    let calls = 0;
    const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => {
      calls += 1;
      if (calls === 1) throw new ApiError(502, "box asleep");
      return [
        { role: "user", content: "old question", tools: [] },
        { role: "assistant", content: "answer", tools: [] },
      ];
    });
    const cachedTranscript = vi.fn(
      async (): Promise<TranscriptTurn[] | null> => [
        { role: "user", content: "old question", tools: [] },
      ],
    );
    const bodies: { history?: unknown[] }[] = [];
    async function* chat(body: { history?: unknown[] }): AsyncGenerator<ChatEvent> {
      bodies.push(body);
      yield { type: "run", run_id: "r1" };
      yield { type: "done" } as ChatEvent;
    }
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ getTranscript, cachedTranscript, listSessions, chat: chat as never });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("old question"));
    await waitFor(() => expect(calls).toBe(1));
    let ok = false;
    await act(async () => {
      ok = await result.current.send("next");
    });
    expect(ok).toBe(true);
    expect(bodies[0]?.history).toHaveLength(2);
  });

  it("a chat deleted elsewhere drops its saved copy from the screen", async () => {
    let gone: () => void = () => {};
    const getTranscript = vi.fn(
      () =>
        new Promise<TranscriptTurn[]>((_, reject) => {
          gone = () => reject(new ApiError(404, "gone"));
        }),
    );
    const cachedTranscript = vi.fn(
      async (): Promise<TranscriptTurn[] | null> => [
        { role: "user", content: "old question", tools: [] },
      ],
    );
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ getTranscript, cachedTranscript, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("old question"));
    await act(async () => gone());
    await waitFor(() => expect(result.current.messages).toHaveLength(0));
  });

  it("never lets a late saved copy land over the box's answer", async () => {
    let copy: (t: TranscriptTurn[] | null) => void = () => {};
    const cachedTranscript = vi.fn(
      () =>
        new Promise<TranscriptTurn[] | null>((resolve) => {
          copy = resolve;
        }),
    );
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "fresh", tools: [] }],
    );
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ getTranscript, cachedTranscript, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("fresh"));
    await act(async () => copy([{ role: "assistant", content: "stale", tools: [] }]));
    expect(result.current.messages.at(-1)?.text).toBe("fresh");
  });

  it("refreshes the sessions list when a sub-agent spawns (live rail)", async () => {
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} };
      yield {
        type: "subagent_spawned",
        tool_call_id: "c1",
        child_id: "k1",
        persona: "research",
        label: "L",
        depth: 1,
      };
      yield { type: "text_delta", text: "done" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ chat, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    const before = listSessions.mock.calls.length;
    await act(async () => {
      await result.current.send("go");
    });
    // The spawn-triggered reload fires on top of the settle reload, so the list is
    // refetched at least twice during the turn (spawn + settle).
    expect(listSessions.mock.calls.length - before).toBeGreaterThanOrEqual(2);
  });

  it("retitles the open chat the moment the server names it, not when the turn settles", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    let title = "";
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      // The server commits the rename before the event goes out.
      title = "FLUX Prompts";
      yield { type: "session_titled", title: "FLUX Prompts" };
      // A long research turn: the rest of it is still running.
      await gate;
      yield { type: "done", stop_reason: "end_turn" };
    }
    const listSessions = vi.fn(async () => [session({ id: "A", title })]);
    const d = deps({ chat, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.active?.title).toBe("");
    let sending: Promise<unknown> = Promise.resolve();
    act(() => {
      sending = result.current.send("go");
    });
    await waitFor(() => expect(result.current.active?.title).toBe("FLUX Prompts"));
    expect(result.current.busy).toBe(true);
    await act(async () => {
      release();
      await sending;
    });
  });

  it("looks again for a title still being written after a short unnamed turn settles", async () => {
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const listSessions = vi.fn(async () => [session({ id: "A", title: "" })]);
    const d = deps({ chat, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    const timers = vi.spyOn(globalThis, "setTimeout");
    await act(async () => {
      await result.current.send("go");
    });
    expect(timers.mock.calls.some(([, ms]) => ms === 6000)).toBe(true);
    timers.mockRestore();
  });

  it("does not refresh the sessions for an unrelated tool's result", async () => {
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "tool_call", id: "w1", name: "web_search", arguments: { query: "q" } };
      yield { type: "tool_result", tool_call_id: "w1", ok: true, summary: "hits" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ chat, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    const before = listSessions.mock.calls.length;
    await act(async () => {
      await result.current.send("go");
    });
    // Only the settle reload.
    expect(listSessions.mock.calls.length - before).toBe(1);
  });

  it("ignores an older sessions reload that answers after a newer one", async () => {
    const answers: ((all: AgentSession[]) => void)[] = [];
    const listSessions = vi.fn(
      () =>
        new Promise<AgentSession[]>((r) => {
          answers.push(r);
        }),
    );
    const d = deps({ listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(answers.length).toBe(1));
    await act(async () => {
      answers[0]?.([session({ id: "A", title: "" })]);
    });
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => {
      result.current.reloadSessions();
      result.current.reloadSessions();
    });
    const [older, newer] = answers.slice(-2);
    await act(async () => {
      newer?.([session({ id: "A", title: "Named" })]);
    });
    await act(async () => {
      older?.([session({ id: "A", title: "" })]);
    });
    expect(result.current.active?.title).toBe("Named");
  });

  it("still applies an older sessions reload when the newer one fails", async () => {
    const answers: { ok: (all: AgentSession[]) => void; fail: (e: Error) => void }[] = [];
    const listSessions = vi.fn(
      () =>
        new Promise<AgentSession[]>((ok, fail) => {
          answers.push({ ok, fail });
        }),
    );
    const d = deps({ listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(answers.length).toBe(1));
    await act(async () => {
      answers[0]?.ok([session({ id: "A", title: "" })]);
    });
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => {
      result.current.reloadSessions();
      result.current.reloadSessions();
    });
    const [older, newer] = answers.slice(-2);
    await act(async () => {
      newer?.fail(new Error("offline"));
    });
    await act(async () => {
      older?.ok([session({ id: "A", title: "Named" })]);
    });
    expect(result.current.active?.title).toBe("Named");
  });

  it("recovers a dropped turn from the transcript WITHOUT canceling the detached run", async () => {
    // A flaky network drops both the stream and the reconnect, but the turn runs detached
    // server-side and finishes on its own. We must NOT force-cancel it: an implicit cancel
    // once orphaned a healthy long sub-agent fan — it killed the parent (persisting a blank
    // spawn step) while the child ran on. Instead, recover the COMPLETED exchange from the
    // transcript once it lands. Only the explicit Stop may cancel.
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "text_delta", text: "partial " };
      throw new Error("network drop");
    }
    const chatResume = vi.fn((): AsyncGenerator<ChatEvent> => {
      throw new Error("reconnect failed");
    });
    const cancelChatRun = vi.fn(async () => {});
    // Empty on open, then the detached run lands its COMPLETE turn (the finished review),
    // which the recovery loop picks up on its next transcript poll.
    let nth = 0;
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> =>
        nth++ === 0 ? [] : [{ role: "assistant", content: "the full answer", tools: [] }],
    );
    const d = deps({ chat, chatResume, cancelChatRun, getTranscript });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("go");
    });
    // The completed turn is recovered and rendered; the healthy run is never canceled.
    await waitFor(() => expect(result.current.messages.at(-1)?.text).toBe("the full answer"));
    expect(cancelChatRun).not.toHaveBeenCalled();
  });

  it("reports a non-image tool as kind 'thinking', not rendering", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      await gate; // a non-image tool is in flight
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "2 notes" };
      yield { type: "text_delta", text: "found it" };
      yield { type: "done", stop_reason: "end_turn" };
    }

    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    await act(async () => {
      await result.current.send("look it up");
    });
    // A running non-image tool reads as thinking (only image tools are "rendering").
    await waitFor(() => expect(result.current.activeTurns[0]?.kind).toBe("thinking"));

    await act(async () => {
      release();
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.activeTurns).toEqual([]));
  });

  it("shows no owner bubble for an approval's outcome, only Jerv's answer", async () => {
    // The outcome is server text: as a bubble it read as the owner saying "Enacted nothing
    // … 0 approvals" (2026-12-23).
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "text_delta", text: "It's up on the TV." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("Enacted 1 of 1.", { proposalOutcome: true });
    });
    await waitFor(() => expect(result.current.messages.at(-1)?.streaming).toBe(false));
    expect(result.current.messages.map((m) => m.role)).toEqual(["assistant"]);
  });

  it("keeps a thinking turn (reasoning, no answer yet) across a chat switch", async () => {
    // Same scoping, but a turn that's mid-THOUGHT rather than rendering: the live
    // reasoning/thinking state must survive A→B→A just like an image render does.
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "reasoning_delta", text: "let me reason about this" };
      await gate;
      yield { type: "text_delta", text: "the answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }

    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    await act(async () => {
      await result.current.send("think hard");
    });
    // Thinking: reasoning is accruing, no answer text yet, still streaming.
    await waitFor(() => expect(result.current.messages.at(-1)?.reasoning).toContain("reason"));
    expect(result.current.messages.at(-1)?.thinking).toBe(true);
    expect(result.current.messages.at(-1)?.text).toBe("");

    act(() => result.current.open(session({ id: "B", title: "B" })));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    expect(result.current.messages).toHaveLength(0);

    // Back to A — the thinking turn is intact and still streaming.
    act(() => result.current.open(session({ id: "A", title: "A" })));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.messages.at(-1)?.reasoning).toContain("reason");
    expect(result.current.messages.at(-1)?.streaming).toBe(true);

    await act(async () => {
      release();
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.messages.at(-1)?.streaming).toBe(false));
    expect(result.current.messages.at(-1)?.text).toContain("the answer");
  });
});

describe("useFullBrain — several chats stream at once", () => {
  afterEach(() => vi.restoreAllMocks());

  // Each chat's turn holds until its own gate opens, and names a run after its chat.
  function gatedChat(): {
    chat: FullBrainDeps["chat"];
    release: (sessionId: string) => void;
  } {
    const gates = new Map<string, () => void>();
    async function* chat(body: ChatRequest, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: `run-${body.session_id}` };
      yield { type: "text_delta", text: `working on ${body.session_id}` };
      await new Promise<void>((resolve, reject) => {
        gates.set(body.session_id, resolve);
        signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      });
      yield { type: "text_delta", text: " — done" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    return { chat, release: (id) => gates.get(id)?.() };
  }

  it("starts a second chat's turn while the first still streams, and Stop ends only the open one", async () => {
    const { chat, release } = gatedChat();
    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    await act(async () => {
      await result.current.send("first");
    });
    await waitFor(() => expect(result.current.busy).toBe(true));

    // Over to B: A's turn is A's business — B's composer sends, not stops.
    act(() => result.current.open(session({ id: "B", title: "B" })));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    expect(result.current.busy).toBe(false);
    expect(result.current.canSend).toBe(true);

    let started = false;
    await act(async () => {
      started = await result.current.send("second");
    });
    expect(started).toBe(true);
    await waitFor(() =>
      expect(result.current.activeTurns.map((t) => t.sessionId).sort()).toEqual(["A", "B"]),
    );
    expect(result.current.busy).toBe(true);

    // Stop on B cancels B's run alone; A keeps streaming.
    await act(async () => {
      result.current.stop();
      await Promise.resolve();
    });
    expect(d.cancelChatRun).toHaveBeenCalledTimes(1);
    expect(d.cancelChatRun).toHaveBeenCalledWith("run-B");
    await waitFor(() => expect(result.current.activeTurns.map((t) => t.sessionId)).toEqual(["A"]));
    expect(result.current.messages.at(-1)?.stopReason).toBe("stopped");

    // A still finishes on its own, and its reply lands in A.
    act(() => result.current.open(session({ id: "A", title: "A" })));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.messages.at(-1)?.streaming).toBe(true);
    await act(async () => {
      release("A");
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.activeTurns).toEqual([]));
    expect(result.current.messages.at(-1)?.text).toBe("working on A — done");
  });

  it("keeps each live chat's meter and slots its own", async () => {
    const gates = new Map<string, () => void>();
    async function* chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
      const tokens = body.session_id === "A" ? 1000 : 50;
      yield { type: "run", run_id: `run-${body.session_id}` };
      yield {
        type: "usage",
        input_tokens: tokens,
        output_tokens: 0,
        context_window: 262144,
        slot: "chat",
      };
      await new Promise<void>((r) => gates.set(body.session_id, r));
      yield { type: "done", stop_reason: "end_turn" };
    }
    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("a");
    });
    await waitFor(() => expect(result.current.usage?.used).toBe(1000));

    act(() => result.current.open(session({ id: "B", title: "B" })));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    await act(async () => {
      await result.current.send("b");
    });
    await waitFor(() => expect(result.current.usage?.used).toBe(50));
    expect(result.current.usage?.slots?.chat?.used).toBe(50);

    // Back to A while both stream: A's figures, not B's.
    act(() => result.current.open(session({ id: "A", title: "A" })));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.usage?.used).toBe(1000);
    expect(result.current.usage?.slots?.chat?.used).toBe(1000);
    await act(async () => {
      gates.get("A")?.();
      gates.get("B")?.();
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.activeTurns).toEqual([]));
  });

  it("hands a send back whole when Stop lands while its files upload", async () => {
    let finishUpload: () => void = () => {};
    const chat = vi.fn(async function* (): AsyncGenerator<ChatEvent> {});
    const d = deps({
      chat,
      uploadChatAttachment: vi.fn(async (_s, f: File) => {
        await new Promise<void>((r) => {
          finishUpload = r;
        });
        return { id: `att-${f.name}`, filename: f.name, media_type: f.type, size_bytes: f.size };
      }),
    });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    let sent: Promise<boolean> = Promise.resolve(true);
    act(() => {
      sent = result.current.send("with a file", {
        files: [new File(["x"], "x.png", { type: "image/png" })],
      });
    });
    await waitFor(() => expect(result.current.busy).toBe(true));
    act(() => result.current.stop());
    let started = true;
    await act(async () => {
      finishUpload();
      started = await sent;
    });
    expect(started).toBe(false);
    expect(chat).not.toHaveBeenCalled();
    expect(result.current.messages).toHaveLength(0);
    expect(result.current.busy).toBe(false);
  });

  it("ends a live turn when its chat is deleted, freeing its slot", async () => {
    const { chat } = gatedChat();
    const d = deps({ chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("doomed");
    });
    await waitFor(() => expect(result.current.activeTurns).toHaveLength(1));

    await act(async () => {
      await result.current.remove("A");
    });
    expect(d.cancelChatRun).toHaveBeenCalledWith("run-A");
    await waitFor(() => expect(result.current.activeTurns).toEqual([]));
  });

  it("refuses a fifth concurrent turn, matching the server's cap of four", async () => {
    const { chat } = gatedChat();
    const ids = ["A", "B", "C", "D", "E"];
    const d = deps({
      chat,
      listSessions: vi.fn(async () =>
        ids.map((id, i) =>
          session({ id, title: id, last_active_at: `2026-06-0${9 - i}T00:00:00Z` }),
        ),
      ),
    });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    for (const id of ids.slice(0, 4)) {
      act(() => result.current.open(session({ id, title: id })));
      await waitFor(() => expect(result.current.active?.id).toBe(id));
      await act(async () => {
        expect(await result.current.send(`go ${id}`)).toBe(true);
      });
    }
    await waitFor(() => expect(result.current.activeTurns).toHaveLength(4));

    act(() => result.current.open(session({ id: "E", title: "E" })));
    await waitFor(() => expect(result.current.active?.id).toBe("E"));
    expect(result.current.busy).toBe(false);
    expect(result.current.canSend).toBe(false);
    let started = true;
    await act(async () => {
      started = await result.current.send("one too many");
    });
    expect(started).toBe(false);
    expect(result.current.messages).toHaveLength(0);
  });
});

describe("useFullBrain — per-conversation model override", () => {
  afterEach(() => vi.restoreAllMocks());

  function recordingChat(bodies: ChatRequest[]) {
    return vi.fn(async function* (body: ChatRequest): AsyncGenerator<ChatEvent> {
      bodies.push(body);
      yield { type: "done", stop_reason: "end_turn" };
    });
  }

  it("sends Compact now on the next turn only", async () => {
    const bodies: ChatRequest[] = [];
    const d = deps({ chat: recordingChat(bodies) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => result.current.setCompactRequested(true));
    expect(result.current.compactRequested).toBe(true);
    await act(async () => {
      await result.current.send("go on");
    });
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.compact).toBe(true);
    expect(result.current.compactRequested).toBe(false);
    await act(async () => {
      await result.current.send("and then");
    });
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]?.compact).toBeUndefined();
  });

  it("rides the chosen model on every send, and clears back to the default", async () => {
    const bodies: ChatRequest[] = [];
    const d = deps({ chat: recordingChat(bodies) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    // Default route: nothing on the wire, nothing shown.
    await act(async () => {
      await result.current.send("hi");
    });
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.model).toBeUndefined();
    expect(bodies[0]?.reasoning_effort).toBeUndefined();
    expect(result.current.modelOverride).toBeNull();
    expect(result.current.effortOverride).toBeNull();

    // A reasoning level with NO model pick rides the default route on its own — the
    // decoupling that lets the owner dial reasoning on Automatic.
    act(() => result.current.setEffortOverride("high"));
    expect(result.current.effortOverride).toBe("high");
    expect(result.current.modelOverride).toBeNull();
    await act(async () => {
      await result.current.send("harder");
    });
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]?.model).toBeUndefined();
    expect(bodies[1]?.reasoning_effort).toBe("high");

    // Add a model pick alongside → both ride the next turn, independently.
    act(() => result.current.setModelOverride({ id: "gpt-oss-120b", label: "GPT-OSS 120B" }));
    expect(result.current.modelOverride?.id).toBe("gpt-oss-120b");
    await act(async () => {
      await result.current.send("again");
    });
    await waitFor(() => expect(bodies).toHaveLength(3));
    expect(bodies[2]?.model).toBe("gpt-oss-120b");
    expect(bodies[2]?.reasoning_effort).toBe("high");

    // Clear the effort but keep the model → only the model rides.
    act(() => result.current.setEffortOverride(null));
    expect(result.current.effortOverride).toBeNull();
    await act(async () => {
      await result.current.send("model only");
    });
    await waitFor(() => expect(bodies).toHaveLength(4));
    expect(bodies[3]?.model).toBe("gpt-oss-120b");
    expect(bodies[3]?.reasoning_effort).toBeUndefined();

    // Clear the model too → back to the default route.
    act(() => result.current.setModelOverride(null));
    expect(result.current.modelOverride).toBeNull();
    await act(async () => {
      await result.current.send("more");
    });
    await waitFor(() => expect(bodies).toHaveLength(5));
    expect(bodies[4]?.model).toBeUndefined();
  });

  it("scopes the pick to its own conversation", async () => {
    const bodies: ChatRequest[] = [];
    const d = deps({ chat: recordingChat(bodies) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    act(() => result.current.setModelOverride({ id: "gpt-oss-120b", label: "GPT-OSS 120B" }));

    // Chat B has no pick — a send there carries no model.
    act(() => result.current.open(session({ id: "B", title: "B" })));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    expect(result.current.modelOverride).toBeNull();
    await act(async () => {
      await result.current.send("from B");
    });
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.model).toBeUndefined();

    // Back to A — its pick is intact.
    act(() => result.current.open(session({ id: "A", title: "A" })));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.modelOverride?.id).toBe("gpt-oss-120b");
  });
});

describe("useFullBrain — sub-agent children survive the mode filter", () => {
  afterEach(() => vi.restoreAllMocks());

  // A spawned child carries its persona as its agent ("research"/…), not the tab's
  // spawner agent, so a naive mode filter would drop it and the SessionsPanel rail
  // would never see it. The exposed list must keep children whose parent is a
  // mode-visible chat (so the panel can nest them) — and only those.
  const jerv = (over: Partial<AgentSession> = {}): AgentSession =>
    session({ id: "jerv1", agent: "jerv", title: "compare towns", ...over });
  const child = (id: string, over: Partial<AgentSession> = {}): AgentSession =>
    session({ id, agent: "research", parent_session_id: "jerv1", title: id, ...over });

  it("keeps research-persona children under their jerv parent in research mode", async () => {
    const d = deps({
      listSessions: vi.fn(async () => [jerv(), child("k1"), child("k2", { agent: "summarize" })]),
    });
    const { result } = renderHook(() => useFullBrain("research", d));
    await waitFor(() => expect(result.current.sessions.length).toBe(3));
    const ids = result.current.sessions.map((s) => s.id).sort();
    expect(ids).toEqual(["jerv1", "k1", "k2"]);
  });

  it("does not leak a research-mode child as an orphan into the fullbrain tab", async () => {
    const d = deps({
      // A curator chat for the fullbrain tab, plus a jerv chat and its child (research tab).
      listSessions: vi.fn(async () => [
        session({ id: "cur1", agent: "curator", title: "brain" }),
        jerv(),
        child("k1"),
      ]),
    });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.sessions.length).toBe(1));
    // Only the curator chat — jerv and its orphan-parented child stay out of this tab.
    expect(result.current.sessions.map((s) => s.id)).toEqual(["cur1"]);
  });
});

describe("useFullBrain — live plan-continuation discovery", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("polls the active session's live-run while its plan is working", async () => {
    vi.useFakeTimers();
    const sessionLiveRun = vi.fn(async () => null);
    const d = deps({
      listSessions: vi.fn(async () => [session({ id: "A", plan_status: "in_work" })]),
      sessionLiveRun,
    });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.active?.id).toBe("A");
    // No running turn to reattach and no poll has elapsed yet.
    expect(sessionLiveRun).not.toHaveBeenCalled();

    // One poll interval later, it looks for a continuation turn started server-side.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(sessionLiveRun).toHaveBeenCalledWith("A");
  });

  it("does not poll when the active session has no plan", async () => {
    vi.useFakeTimers();
    const sessionLiveRun = vi.fn(async () => null);
    const d = deps({
      listSessions: vi.fn(async () => [session({ id: "A" })]),
      sessionLiveRun,
    });
    renderHook(() => useFullBrain("fullbrain", d));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
      await vi.advanceTimersByTimeAsync(8000);
    });
    expect(sessionLiveRun).not.toHaveBeenCalled();
  });
});

// W2 of AGENT_INGEST_CONVERSATION_PLAN.md: an ingested note opens its own agent
// thread under the `note_ingest` persona. The wave's whole deliverable is that the
// owner can LOOK at it, so the Full Brain chat list has to carry it — while the tab
// itself must still land on the Curator, or every captured note hijacks the surface.
describe("useFullBrain — a note conversation belongs to Entry, and is opened by id", () => {
  afterEach(() => vi.restoreAllMocks());

  const withNoteThread = () =>
    deps({
      listSessions: vi.fn(async () => [
        session({
          id: "N",
          title: "milk, eggs, call the vet",
          agent: "note_ingest",
          domain_scopes: [],
          last_active_at: "2026-06-09T00:00:00Z",
        }),
        session({ id: "A", title: "A", last_active_at: "2026-06-02T00:00:00Z" }),
      ]),
    });

  // ⟲ It used to be listed (and opened) on Full Brain. The owner settled on 2026-09-14
  // that a note conversation loads on ENTRY, out of the notes list — so Full Brain must
  // not offer the same chat a second time behind a second picker.
  it("lists the note thread on Entry, not on Full Brain", async () => {
    const { result } = renderHook(() => useFullBrain("entry", withNoteThread()));
    await waitFor(() => expect(result.current.sessions.length).toBeGreaterThan(0));
    expect(result.current.sessions.map((s) => s.id)).toContain("N");

    const brain = renderHook(() => useFullBrain("fullbrain", withNoteThread()));
    await waitFor(() => expect(brain.result.current.active?.id).toBe("A"));
    expect(brain.result.current.sessions.map((s) => s.id)).not.toContain("N");
  });

  // Entry's picker is the notes list, so the controller opens exactly what it is asked
  // for: no landing on the newest note thread, no fresh session, no Chats panel.
  it("opens nothing on Entry until a note is picked", async () => {
    const { result } = renderHook(() => useFullBrain("entry", withNoteThread(), true));
    await waitFor(() => expect(result.current.sessions.length).toBeGreaterThan(0));
    expect(result.current.active).toBeNull();
    expect(result.current.panel).toBe("none");
  });

  it("does not list it on Research", async () => {
    const { result } = renderHook(() => useFullBrain("research", withNoteThread()));
    await waitFor(() => expect(result.current.sessions.length).toBeGreaterThanOrEqual(0));
    expect(result.current.sessions.map((s) => s.id)).not.toContain("N");
  });

  it("lands the tab on the Curator even when a note thread is the newest session", async () => {
    const { result } = renderHook(() => useFullBrain("fullbrain", withNoteThread()));
    await waitFor(() => expect(result.current.active).not.toBeNull());
    expect(result.current.active?.id).toBe("A");
  });

  it("opens the note thread by id, and `close` gives the list back", async () => {
    const { result } = renderHook(() => useFullBrain("entry", withNoteThread()));
    await waitFor(() => expect(result.current.sessions.length).toBeGreaterThan(0));
    act(() => result.current.requestOpen("N"));
    await waitFor(() => expect(result.current.active?.id).toBe("N"));
    // Back out of the note: nothing open, and nothing auto-opens in its place.
    act(() => result.current.close());
    await waitFor(() => expect(result.current.active).toBeNull());
    expect(result.current.active).toBeNull();
  });

  it("never offers it in the new-chat picker — the engine opens it, never a person", async () => {
    const { result } = renderHook(() => useFullBrain("entry", withNoteThread()));
    await waitFor(() => expect(result.current.sessions.length).toBeGreaterThan(0));
    expect(result.current.agentOptions).not.toContain("note_ingest");
    expect(result.current.agentOptions).toEqual([]);
  });

  // Asking for a DIFFERENT note blanks the open one at once — a note's conversation must
  // never render for a beat under the next note's name.
  it("blanks the open thread the moment another is requested", async () => {
    const { result } = renderHook(() => useFullBrain("entry", withNoteThread()));
    await waitFor(() => expect(result.current.sessions.length).toBeGreaterThan(0));
    act(() => result.current.requestOpen("N"));
    await waitFor(() => expect(result.current.active?.id).toBe("N"));
    act(() => result.current.requestOpen("other-note-session"));
    expect(result.current.active).toBeNull();
  });
});

describe("useFullBrain — Minecraft_Dave", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lists and offers Minecraft_Dave on Research, and never on Full Brain", async () => {
    const dave = session({ id: "D", agent: "minecraft_dave", domain_scopes: [] });
    const d = deps({ listSessions: vi.fn(async () => [dave]) });
    const research = renderHook(() => useFullBrain("research", d));
    await waitFor(() => expect(research.result.current.sessions.map((s) => s.id)).toEqual(["D"]));
    expect(research.result.current.agentOptions).toContain("minecraft_dave");
    expect(modeForAgent("minecraft_dave")).toBe("research");
    expect(research.result.current.agentOptions).toContain("traveller_rules");
    expect(modeForAgent("traveller_rules")).toBe("research");

    const fullbrain = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(fullbrain.result.current.agentOptions).toEqual(["curator"]));
    expect(fullbrain.result.current.sessions.map((s) => s.id)).not.toContain("D");
  });
});

/** A run-announcement stream the test pushes into, standing in for GET /api/chat/events. */
function announcements(): {
  stream: (signal?: AbortSignal) => AsyncGenerator<RunAnnouncement>;
  push: (ev: RunAnnouncement) => void;
} {
  const queue: RunAnnouncement[] = [];
  let wake: (() => void) | null = null;
  return {
    stream: async function* (signal?: AbortSignal) {
      while (!signal?.aborted) {
        const next = queue.shift();
        if (next) {
          yield next;
          continue;
        }
        await new Promise<void>((resolve) => {
          wake = resolve;
          signal?.addEventListener("abort", () => resolve(), { once: true });
        });
      }
    },
    push: (ev) => {
      queue.push(ev);
      wake?.();
    },
  };
}

describe("useFullBrain — a turn started elsewhere shows up live", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows the files sent with the owner's words on a turn still running", async () => {
    // Opened from the phone's assistant mid-answer, his bubble showed no screenshot
    // (owner, 2026-12-25): the transcript binds it to his message only once the turn ends.
    const events = announcements();
    const shot = { id: "a1", filename: "screen.jpg", media_type: "image/jpeg", size_bytes: 4 };
    const sessionLiveRun = vi.fn(async () => ({
      runId: "assist-run",
      snapshot: null,
      frameIndex: 0,
      elapsedMs: 0,
      question: "Draw me",
      questionAttachments: [shot],
    }));
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      yield { type: "done", stop_reason: "end_turn" };
    });
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ sessionLiveRun, chatResume, listSessions, chatEvents: events.stream });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => events.push({ type: "run_started", session_id: "A", run_id: "assist-run" }));
    await waitFor(() => expect(result.current.messages[0]?.text).toBe("Draw me"));
    expect(result.current.messages[0]?.attachments).toEqual([shot]);
  });

  it("attaches the open chat to a run the desk panel started: his words, then the reply", async () => {
    // The owner had the chat up while he spoke at the panel, and nothing moved (2026-10-12).
    // The box announces the run; the open chat attaches to its live stream like a reload does.
    const events = announcements();
    let releaseReply: () => void = () => {};
    const replyGate = new Promise<void>((resolve) => {
      releaseReply = resolve;
    });
    const sessionLiveRun = vi.fn(async () => ({
      runId: "panel-run",
      snapshot: null,
      frameIndex: 0,
      elapsedMs: 0,
      question: "How big was the storm?",
    }));
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "t1", name: "web_search", arguments: { query: "storm" } };
      await replyGate;
      yield { type: "text_delta", text: "About 300 miles across." };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const listSessions = vi.fn(async () => [session({ id: "A" })]);
    const d = deps({ sessionLiveRun, chatResume, listSessions, chatEvents: events.stream });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(sessionLiveRun).not.toHaveBeenCalled();

    act(() => events.push({ type: "run_started", session_id: "A", run_id: "panel-run" }));

    // The owner's words at once, then the working step while the reply is still coming.
    await waitFor(() => expect(result.current.messages[0]?.text).toBe("How big was the storm?"));
    expect(result.current.messages[0]?.role).toBe("user");
    await waitFor(() => expect(result.current.messages.at(-1)?.tools[0]?.name).toBe("web_search"));
    expect(result.current.messages.at(-1)?.streaming).toBe(true);
    expect(chatResume).toHaveBeenCalledWith("panel-run", 0, expect.anything());

    releaseReply();
    await waitFor(() => expect(result.current.messages.at(-1)?.streaming).toBe(false));
    expect(result.current.messages.at(-1)?.text).toBe("About 300 miles across.");
  });

  it("refreshes the session list for a run in a chat it has never seen", async () => {
    const events = announcements();
    let listed = [session({ id: "A" })];
    const listSessions = vi.fn(async () => listed);
    const sessionLiveRun = vi.fn(async () => null);
    const d = deps({ listSessions, sessionLiveRun, chatEvents: events.stream });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));

    listed = [session({ id: "A" }), session({ id: "P", title: "Desk panel" })];
    act(() => events.push({ type: "run_started", session_id: "P", run_id: "r1" }));

    await waitFor(() =>
      expect(result.current.sessions.map((s) => s.id)).toEqual(expect.arrayContaining(["P"])),
    );
    expect(result.current.active?.id).toBe("A");
    expect(sessionLiveRun).not.toHaveBeenCalled();
  });

  it("does not attach a second time to a turn it is already streaming", async () => {
    const events = announcements();
    let finish: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const chat = vi.fn(async function* (_b: ChatRequest): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "own" };
      await gate;
      yield { type: "text_delta", text: "done" };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const sessionLiveRun = vi.fn(async () => null);
    const d = deps({ chat, sessionLiveRun, chatEvents: events.stream });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => {
      void result.current.send("hello");
    });
    await waitFor(() => expect(chat).toHaveBeenCalled());
    act(() => events.push({ type: "run_started", session_id: "A", run_id: "own" }));
    finish();
    await waitFor(() => expect(result.current.messages.at(-1)?.streaming).toBe(false));
    expect(sessionLiveRun).not.toHaveBeenCalled();
  });
});

describe("useFullBrain — the meter's per-slot fill", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lays the turn's live slots over the chat's stored ones", async () => {
    async function* chat(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield {
        type: "subagent_usage",
        tool_call_id: "c1",
        child_id: "k1",
        used: 90_000,
        context_window: 512_000,
      };
      // A later, smaller child does not lower the research slot's figure for this turn.
      yield {
        type: "subagent_usage",
        tool_call_id: "c1",
        child_id: "k2",
        used: 30_000,
        context_window: 512_000,
      };
      yield {
        type: "usage",
        input_tokens: 40_000,
        output_tokens: 500,
        context_window: 1_000_000,
        slot: "interactive",
      };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const stored = session({
      id: "A",
      context_tokens: 20_000,
      context_window: 1_000_000,
      context_slots: {
        interactive: { used: 20_000, window: 1_000_000 },
        scheduled: { used: 70_000, window: 1_000_000 },
      },
    });
    const d = deps({ chat, listSessions: vi.fn(async () => [stored]) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    // Reopened: the stored slots ride the restored headline.
    await waitFor(() => expect(result.current.usage?.slots?.scheduled?.used).toBe(70_000));

    await act(async () => {
      await result.current.send("research this");
    });
    await waitFor(() =>
      expect(result.current.usage?.slots).toEqual({
        interactive: { used: 40_500, window: 1_000_000 },
        scheduled: { used: 70_000, window: 1_000_000 },
        research: { used: 90_000, window: 512_000 },
      }),
    );
  });
});

describe("useFullBrain — a plan step's growth on the meter", () => {
  afterEach(() => vi.restoreAllMocks());

  it("adds each step run's growth to the chat's own fill until the chat's own turn", async () => {
    const step = (run: string, used: number[]) =>
      async function* (): AsyncGenerator<ChatEvent> {
        yield { type: "run", run_id: run };
        for (const input of used) {
          yield {
            type: "usage",
            input_tokens: input,
            output_tokens: 0,
            context_window: 1_048_576,
            slot: "scheduled",
          };
        }
        yield { type: "done", stop_reason: "end_turn" };
      };
    const streams = [
      step("r1", [60_000, 64_000]),
      step("r2", [60_000, 63_000]),
      async function* (): AsyncGenerator<ChatEvent> {
        yield { type: "run", run_id: "r3" };
        yield {
          type: "usage",
          input_tokens: 240_000,
          output_tokens: 0,
          context_window: 1_048_576,
          slot: "interactive",
        };
        yield { type: "done", stop_reason: "end_turn" };
      },
    ];
    let i = 0;
    const chat = () => (streams[i++] as () => AsyncGenerator<ChatEvent>)();
    const stored = session({
      id: "A",
      context_tokens: 226_000,
      context_window: 1_048_576,
      context_slots: { interactive: { used: 226_000, window: 1_048_576 } },
    });
    const d = deps({ chat, listSessions: vi.fn(async () => [stored]) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("step one");
    });
    await waitFor(() => expect(result.current.usage?.used).toBe(230_000));
    // A second step's growth adds to the first's instead of replacing it.
    await act(async () => {
      await result.current.send("step two");
    });
    await waitFor(() => expect(result.current.usage?.used).toBe(233_000));
    // The chat's own turn reads its real prompt, which holds the steps' work.
    await act(async () => {
      await result.current.send("and now");
    });
    await waitFor(() => expect(result.current.usage?.used).toBe(240_000));
  });
});

describe("chatHeadline", () => {
  const own = { used: 226_000, window: 1_000_000 };

  it("shows the chat's own slot while a plan step streams on the scheduled slot", () => {
    const step = { used: 70_000, base: 68_000, window: 1_000_000, slot: "scheduled" };
    expect(chatHeadline(step, own, null)?.used).toBe(226_000);
  });

  it("adds what the plan steps have grown the chat by on top of its own slot", () => {
    const step = { used: 70_000, base: 68_000, window: 1_000_000, slot: "scheduled" };
    expect(chatHeadline(step, own, null, 5_000)).toEqual({
      used: 231_000,
      base: 226_000,
      window: 1_000_000,
      slot: "interactive",
    });
    // A live turn of the chat's own reads its real prompt, which already holds the steps'.
    const live = { used: 240_000, base: 236_000, window: 1_000_000, slot: "interactive" };
    expect(chatHeadline(live, own, null, 5_000)).toBe(live);
  });

  it("sums each step run's growth once, keeping the most each was seen to add", () => {
    expect(stepGrowth(undefined, 226_000)).toBe(0);
    expect(stepGrowth({ own: 226_000, runs: { r1: 2_000, r2: 3_000 } }, 226_000)).toBe(5_000);
  });

  it("adds none once the chat's own fill has moved past the one the growth was counted over", () => {
    // The chat's own turn ran on another device: its stored fill already holds the steps' work.
    expect(stepGrowth({ own: 226_000, runs: { r1: 5_000 } }, 240_000)).toBe(0);
  });

  it("keeps a live figure from the chat's own slot, with its carried base", () => {
    const live = { used: 230_000, base: 226_000, window: 1_000_000, slot: "interactive" };
    expect(chatHeadline(live, own, null)).toBe(live);
  });

  it("restores a reopened chat from its own slot over a step's stored headline", () => {
    const stored = { used: 70_000, base: 70_000, window: 1_000_000 };
    expect(chatHeadline(null, own, stored)?.used).toBe(226_000);
  });

  it("falls back to the live or stored figure when no own slot is known", () => {
    const step = { used: 70_000, base: 70_000, window: 1_000_000, slot: "scheduled" };
    expect(chatHeadline(step, undefined, null)).toBe(step);
    expect(chatHeadline(null, undefined, null)).toBeNull();
  });
});

describe("useFullBrain — messaging jerv mid-turn", () => {
  afterEach(() => vi.restoreAllMocks());

  // A turn that holds after its first tool step until `release`, then optionally reports the
  // note read on that step, and settles.
  function heldTurn(readId: string | null) {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const bodies: ChatRequest[] = [];
    async function* chat(body: ChatRequest, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
      bodies.push(body);
      yield { type: "run", run_id: `r${bodies.length}` };
      if (bodies.length > 1) {
        yield { type: "done", stop_reason: "end_turn" };
        return;
      }
      yield { type: "tool_call", id: "c1", name: "web_fetch", arguments: {} };
      await gate;
      // A stopped fetch throws, as the real stream does.
      if (signal?.aborted) throw new DOMException("aborted", "AbortError");
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "page" };
      if (readId) {
        yield {
          type: "owner_note_read",
          tool_call_id: "c1",
          notes: [{ id: readId, text: "skip Estero", sent_at: 1, read_at: 2 }],
        };
      }
      yield { type: "text_delta", text: "answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    return { chat, bodies, release: () => release() };
  }

  it("shows a sent message waiting, then read once jerv's step takes it", async () => {
    const turn = heldTurn("n1");
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("shelters near Mom?");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    let ok: boolean | undefined;
    await act(async () => {
      ok = await result.current.sendMidTurn("skip Estero");
    });
    expect(ok).toBe(true);
    expect(sendOwnerNote).toHaveBeenCalledWith("r1", "skip Estero", []);
    await waitFor(() =>
      expect(result.current.messages.at(-1)?.notes).toEqual([
        { id: "n1", text: "skip Estero", sentAt: 1000, local: true },
      ]),
    );
    await act(async () => turn.release());
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(result.current.messages.at(-1)?.notes?.[0]?.readAt).toBe(2000);
    // Read, so nothing is sent again.
    expect(turn.bodies).toHaveLength(1);
  });

  it("uploads a mid-turn message's files first and names them on the note", async () => {
    const turn = heldTurn("n1");
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("shelters near Mom?");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    const shot = new File(["x"], "shot.png", { type: "image/png" });
    await act(async () => {
      expect(await result.current.sendMidTurn("this fade", [shot])).toBe(true);
    });
    expect(d.uploadChatAttachment).toHaveBeenCalledWith("A", shot);
    const [, , ids] = sendOwnerNote.mock.calls[0] as unknown as [string, string, string[]];
    expect(ids).toHaveLength(1);
    await waitFor(() =>
      expect(result.current.messages.at(-1)?.notes?.[0]?.files?.[0]?.filename).toBe("shot.png"),
    );
    await act(async () => turn.release());
  });

  it("sends an unread note's files with it as the next message, by id", async () => {
    const turn = heldTurn(null);
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("shelters near Mom?");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    const shot = new File(["x"], "shot.png", { type: "image/png" });
    await act(async () => {
      await result.current.sendMidTurn("", [shot]);
    });
    await act(async () => turn.release());
    await waitFor(() => expect(turn.bodies).toHaveLength(2));
    expect(turn.bodies[1]?.attachment_ids).toHaveLength(1);
    // Uploaded once, for the note: the next message names it rather than uploading again.
    expect(d.uploadChatAttachment).toHaveBeenCalledTimes(1);
  });

  it("sends a message jerv never read as the next one once the turn ends", async () => {
    const turn = heldTurn(null);
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("shelters near Mom?");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    await act(async () => {
      await result.current.sendMidTurn("also pets");
    });
    await waitFor(() => expect(result.current.messages.at(-1)?.notes).toHaveLength(1));
    await act(async () => turn.release());
    await waitFor(() => expect(turn.bodies).toHaveLength(2));
    expect(turn.bodies[1]?.message).toBe("also pets");
    const late = result.current.messages.find((m) => m.role === "user" && m.lateNote);
    expect(late?.text).toBe("also pets");
    // The waiting bubble is gone from the turn it never reached.
    expect(result.current.messages.some((m) => m.notes?.length)).toBe(false);
  });

  it("sends an unread correction on with its words, leaving the composer's quotes", async () => {
    const turn = heldTurn(null);
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("She be the widget");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    await act(async () => {
      await result.current.correctLast("She be the widget", "Show me the widget");
    });
    await waitFor(() => expect(result.current.messages.at(-1)?.notes).toHaveLength(1));
    act(() => result.current.addComposerRef({ kind: "quote", role: "assistant", text: "later" }));
    await act(async () => turn.release());
    await waitFor(() => expect(turn.bodies).toHaveLength(2));
    const words = "(Correcting my earlier message: “She be the widget”)\nShow me the widget";
    expect(turn.bodies[1]?.message).toBe(words);
    // Its correction is in its words; the quote waits for the owner's own next message.
    expect(turn.bodies[1]?.refs).toBeUndefined();
    expect(result.current.messages.findLast((m) => m.role === "user")?.refs ?? []).toEqual([]);
    expect(result.current.composerRefs).toHaveLength(1);
  });

  it("hands unread words back to the box on Stop instead of starting a turn", async () => {
    const turn = heldTurn(null);
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("shelters near Mom?");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    await act(async () => {
      await result.current.sendMidTurn("never mind");
    });
    await waitFor(() => expect(result.current.messages.at(-1)?.notes).toHaveLength(1));
    act(() => result.current.stop());
    // Let the stopped stream end; nothing is sent after it.
    await act(async () => turn.release());
    await waitFor(() => expect(result.current.restoredText).toBe("never mind"));
    expect(result.current.messages.some((m) => m.notes?.length)).toBe(false);
    expect(turn.bodies).toHaveLength(1);
  });

  it("hands a message back to the box when Stop lands while it is on its way", async () => {
    const turn = heldTurn(null);
    let answer: (v: { id: string; sentAt: number }) => void = () => {};
    const sendOwnerNote = vi.fn(
      () =>
        new Promise<{ id: string; sentAt: number }>((r) => {
          answer = r;
        }),
    );
    const d = deps({ chat: turn.chat, sendOwnerNote });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("hi");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    let sent: Promise<boolean> = Promise.resolve(false);
    act(() => {
      sent = result.current.sendMidTurn("wait, no");
    });
    act(() => result.current.stop());
    await act(async () => {
      answer({ id: "n1", sentAt: 1 });
      // True: the box must not also queue it.
      expect(await sent).toBe(true);
    });
    await waitFor(() => expect(result.current.restoredText).toBe("wait, no"));
    expect(result.current.messages.some((m) => m.notes?.length)).toBe(false);
    await act(async () => turn.release());
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(turn.bodies).toHaveLength(1);
  });

  it("shows a reattached turn's waiting messages, and offers Send only where it lands", async () => {
    let resume: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resume = r;
    });
    async function* chatResume(): AsyncGenerator<ChatEvent> {
      await gate;
      yield {
        type: "owner_note_read",
        tool_call_id: "c1",
        notes: [{ id: "n1", text: "skip Estero", sent_at: 1, read_at: 2 }],
      };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const d = deps({
      listSessions: vi.fn(async () => [session({ id: "A", last_run_status: "running" })]),
      sessionLiveRun: vi.fn(async () => ({
        runId: "r9",
        snapshot: null,
        frameIndex: 0,
        elapsedMs: 0,
        takesNotes: true,
        waitingNotes: [{ id: "n1", text: "skip Estero", sentAt: 1000 }],
      })),
      chatResume,
      sendOwnerNote: vi.fn(async () => ({ id: "n2", sentAt: 1 })),
    });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    // Waiting, as the server still holds it.
    await waitFor(() =>
      expect(result.current.messages.at(-1)?.notes).toEqual([
        { id: "n1", text: "skip Estero", sentAt: 1000 },
      ]),
    );
    expect(result.current.canMessageMidTurn).toBe(true);
    await act(async () => resume());
    await waitFor(() => expect(result.current.messages.at(-1)?.notes?.[0]?.readAt).toBe(2000));
  });

  it("offers no mid-turn Send on a reattached turn that takes none", async () => {
    const d = deps({
      listSessions: vi.fn(async () => [session({ id: "A", last_run_status: "running" })]),
      sessionLiveRun: vi.fn(async () => ({
        runId: "r9",
        snapshot: null,
        frameIndex: 0,
        elapsedMs: 0,
      })),
      chatResume: async function* (_r: string, _a: number, signal?: AbortSignal) {
        await new Promise((r) => signal?.addEventListener("abort", r));
      },
      sendOwnerNote: vi.fn(async () => null),
    });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.busy).toBe(true));
    expect(result.current.canMessageMidTurn).toBe(false);
    act(() => result.current.stop());
  });

  it("reports a message the turn could no longer take as not sent", async () => {
    const turn = heldTurn(null);
    const d = deps({ chat: turn.chat, sendOwnerNote: vi.fn(async () => null) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("hi");
    });
    await waitFor(() => expect(result.current.canMessageMidTurn).toBe(true));
    await act(async () => {
      expect(await result.current.sendMidTurn("late")).toBe(false);
    });
    expect(result.current.messages.at(-1)?.notes).toBeUndefined();
    await act(async () => turn.release());
  });
});

describe("useFullBrain — a chat opened from another", () => {
  afterEach(() => vi.restoreAllMocks());

  const three = () =>
    deps({
      listSessions: vi.fn(async () =>
        ["A", "B", "C"].map((id) => session({ id, agent: "jerv", domain_scopes: [] })),
      ),
    });

  it("goes back through each chat it came from, and is no helper's chat", async () => {
    const { result } = renderHook(() => useFullBrain("research", three()));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => result.current.openLinked("B"));
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    act(() => result.current.openLinked("C"));
    await waitFor(() => expect(result.current.backChat).toBe("B"));
    expect(result.current.parentChat).toBeNull();
    act(() => void result.current.backToParent());
    await waitFor(() => expect(result.current.active?.id).toBe("B"));
    act(() => void result.current.backToParent());
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    expect(result.current.backChat).toBeNull();
    expect(result.current.backToParent()).toBe(false);
  });

  it("keeps no way back once another chat is picked from the list", async () => {
    const { result } = renderHook(() => useFullBrain("research", three()));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => result.current.openLinked("B"));
    await waitFor(() => expect(result.current.backChat).toBe("A"));
    act(() => result.current.open(session({ id: "C", agent: "jerv", domain_scopes: [] })));
    await waitFor(() => expect(result.current.active?.id).toBe("C"));
    expect(result.current.backChat).toBeNull();
  });
});

describe("useFullBrain — the meter of a turn it attaches to", () => {
  afterEach(() => vi.restoreAllMocks());

  it("starts from the snapshot's fill, not 0, and keeps the turn's own base", async () => {
    // A new chat's first turn read 0/1M minutes into a slow fetch after the app came back to
    // it (2026-12-22): the resumed stream starts past the usage frames already sent.
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const sessionLiveRun = vi.fn(async () => ({
      runId: "r1",
      snapshot: null,
      frameIndex: 40,
      elapsedMs: 90_000,
      usage: {
        used: 61_000,
        base: 52_000,
        window: 1_048_576,
        slot: "interactive",
        slots: {
          interactive: { used: 61_000, window: 1_048_576 },
          research: { used: 90_000, window: 524_288 },
        },
      },
    }));
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      await gate;
      yield {
        type: "subagent_usage",
        tool_call_id: "c1",
        child_id: "k2",
        used: 30_000,
        context_window: 524_288,
      };
      yield {
        type: "usage",
        input_tokens: 70_000,
        output_tokens: 400,
        context_window: 1_048_576,
        slot: "interactive",
      };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const listSessions = vi.fn(async () => [session({ id: "A", last_run_status: "running" })]);
    const d = deps({ sessionLiveRun, chatResume, listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.usage?.used).toBe(61_000));
    expect(result.current.usage?.base).toBe(52_000);
    expect(chatResume).toHaveBeenCalledWith("r1", 40, expect.anything());

    act(() => release());
    await waitFor(() => expect(result.current.usage?.used).toBe(70_400));
    expect(result.current.usage?.base).toBe(52_000);
    expect(result.current.usage?.slots?.research?.used).toBe(90_000);
  });

  it("adds an attached plan step's growth to the chat's own fill at once", async () => {
    const sessionLiveRun = vi.fn(async () => ({
      runId: "step-1",
      snapshot: null,
      frameIndex: 12,
      elapsedMs: 30_000,
      usage: {
        used: 66_000,
        base: 60_000,
        window: 1_048_576,
        slot: "scheduled",
        slots: { scheduled: { used: 66_000, window: 1_048_576 } },
      },
    }));
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {
      await new Promise<void>(() => {});
    });
    const stored = session({
      id: "A",
      last_run_status: "running",
      context_tokens: 226_000,
      context_window: 1_048_576,
      context_slots: { interactive: { used: 226_000, window: 1_048_576 } },
    });
    const d = deps({ sessionLiveRun, chatResume, listSessions: vi.fn(async () => [stored]) });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.usage?.used).toBe(232_000));
  });
});

describe("useFullBrain — the message menu", () => {
  afterEach(() => vi.restoreAllMocks());

  function answering() {
    const bodies: ChatRequest[] = [];
    async function* chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
      bodies.push(body);
      yield { type: "run", run_id: `r${bodies.length}` };
      yield { type: "text_delta", text: `answer ${bodies.length}` };
      yield { type: "done", stop_reason: "end_turn" };
    }
    return { chat, bodies };
  }

  it("sends a quote by reference, draws it on the bubble, then clears the composer", async () => {
    const turn = answering();
    const d = deps({ chat: turn.chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("first");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    act(() =>
      result.current.addComposerRef({ kind: "quote", role: "assistant", text: "answer 1" }),
    );
    await act(async () => {
      await result.current.send("why that?");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(turn.bodies[1]?.refs).toEqual([{ kind: "quote", role: "assistant", text: "answer 1" }]);
    expect(turn.bodies[1]?.edit_of).toBeUndefined();
    expect(result.current.messages.at(-2)?.refs?.[0]).toMatchObject({
      kind: "quote",
      excerpt: "answer 1",
      seq: null,
    });
    expect(result.current.composerRefs).toHaveLength(0);
  });

  it("leaves the composer's quotes for its own next message when an edit reruns", async () => {
    const turn = answering();
    const d = deps({ chat: turn.chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("first");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    act(() =>
      result.current.addComposerRef({ kind: "quote", role: "assistant", text: "answer 1" }),
    );
    await act(async () => {
      await result.current.editLast("first, fixed");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(turn.bodies[1]?.refs).toBeUndefined();
    expect(result.current.composerRefs).toHaveLength(1);
  });

  it("keeps a late note's worded correction on it when it is edited", async () => {
    const turn = answering();
    const d = deps({ chat: turn.chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    const lead = "(Correcting my earlier message: “Monday”)\n";
    await act(async () => {
      await result.current.send(`${lead}Tuesday`);
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    await act(async () => {
      await result.current.editLast("Wednesday");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(turn.bodies[1]?.message).toBe(`${lead}Wednesday`);
  });

  it("drops one reference by its place and keeps the rest", async () => {
    const d = deps();
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => {
      result.current.addComposerRef({ kind: "quote", role: "assistant", text: "one" });
      result.current.addComposerRef({ kind: "quote", role: "user", text: "two" });
    });
    act(() => result.current.dropComposerRef(0));
    expect(result.current.composerRefs.map((r) => r.text)).toEqual(["two"]);
  });

  it("reruns an edited latest message in place of the old exchange", async () => {
    const turn = answering();
    const d = deps({ chat: turn.chat });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    await act(async () => {
      await result.current.send("where is the portl");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    await act(async () => {
      await result.current.editLast("where is the portal");
    });
    await waitFor(() => expect(result.current.busy).toBe(false));
    const body = turn.bodies[1];
    expect(body?.edit_of).toBe("where is the portl");
    expect(body?.message).toBe("where is the portal");
    // The rerun's history stops before the message it replaces.
    expect(body?.history).toEqual([]);
    expect(result.current.messages.map((m) => [m.role, m.text, m.edited ?? false])).toEqual([
      ["user", "where is the portal", true],
      ["assistant", "answer 2", false],
    ]);
    // The rerun's answer is a new turn at an old place: its read-aloud key is not the old one's.
    expect(result.current.turnKey(1)).not.toBe("1");
  });

  it("shows the chat as the box has it when an edit comes back 409", async () => {
    const bodies: ChatRequest[] = [];
    // biome-ignore lint/correctness/useYield: the refused edit yields nothing
    async function* chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
      bodies.push(body);
      if (body.edit_of !== undefined) throw new ApiError(409, "your last message changed");
    }
    const stored: TranscriptTurn[] = [
      { role: "user", content: "newer", tools: [], seq: 3 },
      { role: "assistant", content: "ok", tools: [], seq: 4 },
    ];
    const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => stored);
    const d = deps({ chat, getTranscript });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages).toHaveLength(2));
    await act(async () => {
      await result.current.editLast("newest");
    });
    await waitFor(() => expect(result.current.refusal).toBe("your last message changed"));
    await waitFor(() =>
      expect(result.current.messages.map((m) => m.text)).toEqual(["newer", "ok"]),
    );
  });

  it("carries a reloaded turn's seq, time and menu marks onto its message", async () => {
    const stored: TranscriptTurn[] = [
      { role: "assistant", content: "hello", tools: [], seq: 1, at: "2026-12-24T10:00:00Z" },
      {
        role: "user",
        content: "this",
        tools: [],
        seq: 2,
        meta: {
          refs: [{ kind: "quote", role: "assistant", seq: 1, at: null, excerpt: "hello" }],
          edited: true,
        },
      },
    ];
    const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => stored);
    const d = deps({ getTranscript });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.messages).toHaveLength(2));
    expect(result.current.messages[0]).toMatchObject({ seq: 1, at: "2026-12-24T10:00:00Z" });
    expect(result.current.messages[1]).toMatchObject({ seq: 2, edited: true });
    expect(result.current.messages[1]?.refs?.[0]?.seq).toBe(1);
  });
});

describe("useFullBrain — a widget's Ask Dave", () => {
  afterEach(() => vi.restoreAllMocks());

  it.each([
    [{ widgetAsk: "w1" }, true],
    [undefined, undefined],
  ])(
    "posts the message as the owner's, marked widget_ask only from Ask Dave",
    async (opts, flag) => {
      const sent: ChatRequest[] = [];
      async function* chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
        sent.push(body);
        yield { type: "run", run_id: "r1" };
        yield { type: "done" } as ChatEvent;
      }
      const d = deps({ chat: chat as never });
      const { result } = renderHook(() => useFullBrain("fullbrain", d));
      await waitFor(() => expect(result.current.active?.id).toBe("A"));
      await act(async () => {
        await result.current.send("What is inside 35 nm?", opts);
      });
      await waitFor(() => expect(sent).toHaveLength(1));
      expect(sent[0]?.message).toBe("What is inside 35 nm?");
      expect(sent[0]?.widget_ask).toBe(flag);
      expect(sent[0]?.widget_id).toBe(flag ? "w1" : undefined);
    },
  );
});

// A notification's tap reads just its chat, so the chat shows while the whole list (seconds
// at thousands of chats) is still on its way, and the list landing never swaps the newest
// chat in over it.
describe("useFullBrain — opening a chat already read", () => {
  afterEach(() => vi.restoreAllMocks());

  it("opens it before the list answers, and keeps it once the list does", async () => {
    let answer: (all: AgentSession[]) => void = () => {};
    const listed = new Promise<AgentSession[]>((resolve) => {
      answer = resolve;
    });
    const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => []);
    const d = deps({ listSessions: vi.fn(() => listed), getTranscript });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));

    act(() => result.current.requestOpen("N", session({ id: "N", title: "Read alone" })));
    expect(result.current.active?.id).toBe("N");
    await waitFor(() => expect(getTranscript).toHaveBeenCalledWith("N"));

    await act(async () =>
      answer([
        session({ id: "A", title: "Newest", last_active_at: "2026-06-03T00:00:00Z" }),
        session({ id: "N", title: "From the list", last_active_at: "2026-06-02T00:00:00Z" }),
      ]),
    );
    await waitFor(() => expect(result.current.active?.title).toBe("From the list"));
    expect(result.current.active?.id).toBe("N");
  });

  it("lets the owner move on before the list lands, and the list doesn't take them back", async () => {
    let answer: (all: AgentSession[]) => void = () => {};
    const later = new Promise<AgentSession[]>((resolve) => {
      answer = resolve;
    });
    let reads = 0;
    const listSessions = vi.fn(async () =>
      reads++ === 0 ? [session({ id: "A" }), session({ id: "B" })] : later,
    );
    const d = deps({ listSessions });
    const { result } = renderHook(() => useFullBrain("fullbrain", d));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    // A chat newer than the list: shown from its own read while the list is fetched again.
    act(() => result.current.requestOpen("N", session({ id: "N" })));
    expect(result.current.active?.id).toBe("N");
    act(() => result.current.open(session({ id: "B" })));
    await act(async () =>
      answer([session({ id: "N" }), session({ id: "A" }), session({ id: "B" })]),
    );
    expect(result.current.active?.id).toBe("B");
  });

  it("keeps the tapped chat over the tab's fresh one still being made", async () => {
    let made: (s: AgentSession) => void = () => {};
    const createSession = vi.fn(
      () =>
        new Promise<AgentSession>((resolve) => {
          made = resolve;
        }),
    );
    const d = deps({ listSessions: vi.fn(async () => []), createSession });
    const { result } = renderHook(() => useFullBrain("fullbrain", d, true));
    await waitFor(() => expect(createSession).toHaveBeenCalled());
    act(() => result.current.requestOpen("N", session({ id: "N" })));
    await act(async () => made(session({ id: "fresh" })));
    expect(result.current.active?.id).toBe("N");
  });

  it("ignores a read of some other chat and waits for the list", async () => {
    const { result } = renderHook(() => useFullBrain("fullbrain", deps()));
    await waitFor(() => expect(result.current.active?.id).toBe("A"));
    act(() => result.current.requestOpen("C", session({ id: "Z" })));
    expect(result.current.active).toBeNull();
  });
});
