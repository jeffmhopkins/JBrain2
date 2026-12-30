import { describe, expect, it } from "vitest";
import type { TranscriptTurn } from "./types";
import { LEGACY_VOICE_PREFIX, fromTurn } from "./useFullBrain";

// The transcript hydrator has to survive a server-authored tool step that omits `sources`.
// A background deepest-research progress tick persists exactly such a step (deepest_progress.
// _deepest_view_step), and `t.tools.map` is eager — so one un-guarded `tool.sources.map`
// would throw and blank the ENTIRE session on reopen, not just that step. These drive the
// real fromTurn over the exact persisted shape; the deserialization path had no test before.

// A persisted deepest-run progress turn as the backend actually stores it: a raw dict with
// no `sources` key. The TS type says `sources` is required, but the wire is `list[dict]` —
// so we cast to model the real (looser) runtime payload.
function deepestProgressTurn(withSources: boolean): TranscriptTurn {
  const tool = {
    name: "deepest_research",
    args: {},
    ok: true,
    summary: "",
    ...(withSources ? { sources: [] } : {}),
    view: {
      view: "deepest_run",
      surface: "inline",
      data: { round: 2, sources: 5, coverage: "in progress", status: "running", step: 5 },
      refs: [],
    },
  };
  return {
    role: "assistant",
    content: "Deepest research · round 2 · 5 finding(s) so far · in progress · still going",
    tools: [tool as unknown as TranscriptTurn["tools"][number]],
  };
}

describe("fromTurn", () => {
  it("seeds a running tool's streamed progress from a live turn's snapshot", () => {
    const progress = { step: 3, total: 0, preview: "## Top", reasoning: "Let me think." };
    const msg = fromTurn({
      role: "assistant",
      content: "",
      tools: [{ id: "d1", name: "deep_research", ok: null, sources: [], progress }],
    });
    // The writer's later deltas add onto this, not onto nothing.
    expect(msg.tools[0]?.progress).toEqual(progress);
  });

  it("replays the mid-turn messages jerv read, from the steps that carried them", () => {
    const msg = fromTurn({
      role: "assistant",
      content: "answer",
      tools: [
        { id: "c1", name: "web_fetch", ok: true, sources: [] },
        {
          id: "c2",
          name: "web_fetch",
          ok: true,
          sources: [],
          owner_notes: [{ id: "n1", text: "skip Estero", sent_at: 10, read_at: 12 }],
        },
      ],
    });
    expect(msg.notes).toEqual([
      { id: "n1", text: "skip Estero", sentAt: 10_000, readAt: 12_000, readOn: "c2" },
    ]);
    expect(fromTurn({ role: "assistant", content: "x", tools: [] }).notes).toBeUndefined();
  });

  it("does not throw on a server-authored step that omits sources (deepest tick)", () => {
    // Before the `?? []` guard this threw `Cannot read properties of undefined (reading 'map')`.
    expect(() => fromTurn(deepestProgressTurn(false))).not.toThrow();
    const msg = fromTurn(deepestProgressTurn(false));
    expect(msg.tools[0]?.sources).toEqual([]);
    // The deepest_run view still round-trips so the card renders.
    expect(msg.views[0]?.view).toBe("deepest_run");
  });

  it("preserves an explicit empty sources array (canonical shape)", () => {
    const msg = fromTurn(deepestProgressTurn(true));
    expect(msg.tools[0]?.sources).toEqual([]);
    expect(msg.views[0]?.view).toBe("deepest_run");
  });

  it("maps real note sources through", () => {
    const turn: TranscriptTurn = {
      role: "assistant",
      content: "answer",
      tools: [
        {
          id: "t1",
          name: "search",
          ok: true,
          sources: [{ note_id: "n1", domain: "general", snippet: "hit" }],
        },
      ],
    };
    expect(fromTurn(turn).tools[0]?.sources).toEqual([
      { noteId: "n1", domain: "general", text: "hit" },
    ]);
  });

  it("carries the stored turn's total wall time onto the message", () => {
    const turn: TranscriptTurn = {
      role: "assistant",
      content: "a",
      tools: [],
      elapsed_ms: 112_000,
    };
    expect(fromTurn(turn).elapsedMs).toBe(112_000);
    expect(fromTurn({ ...turn, elapsed_ms: null }).elapsedMs).toBeUndefined();
    expect(fromTurn({ role: "user", content: "q", tools: [] }).elapsedMs).toBeUndefined();
  });
});

describe("fromTurn on an old desk-panel turn", () => {
  const turn = (role: "user" | "assistant", content: string): TranscriptTurn => ({
    role,
    content,
    tools: [],
  });

  it("shows only what the owner said, without the stored voice prefix", () => {
    const said = fromTurn(turn("user", `${LEGACY_VOICE_PREFIX}How big was the storm?`));
    expect(said.text).toBe("How big was the storm?");
  });

  it("leaves a typed message and an answer that merely quote it alone", () => {
    expect(fromTurn(turn("user", "How big was the storm?")).text).toBe("How big was the storm?");
    const answer = `${LEGACY_VOICE_PREFIX}is what the panel used to send.`;
    expect(fromTurn(turn("assistant", answer)).text).toBe(answer);
  });
});

describe("fromTurn on a card's tap", () => {
  const user = (content: string, meta?: Record<string, unknown>): TranscriptTurn =>
    ({ role: "user", content, tools: [], ...(meta ? { meta } : {}) }) as unknown as TranscriptTurn;

  it("marks a turn a card's tap started, so no bubble is drawn for it", () => {
    expect(
      fromTurn(user("I allowed the widget iss. Run it.", { card_answer: "widget_allow" }))
        .cardAnswer,
    ).toBe("widget_allow");
    // An older chat's, by its exact words.
    expect(fromTurn(user("Go ahead and read my health statistics in this chat.")).cardAnswer).toBe(
      "health_chat",
    );
    expect(fromTurn(user("How was my sleep last night?")).cardAnswer).toBeUndefined();
  });

  it("never marks one of Dave's turns", () => {
    const said = {
      role: "assistant",
      content: "Go ahead and read my health statistics in this chat.",
      tools: [],
    } as unknown as TranscriptTurn;
    expect(fromTurn(said).cardAnswer).toBeUndefined();
  });
});
