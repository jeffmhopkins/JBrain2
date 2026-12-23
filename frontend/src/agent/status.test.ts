import { describe, expect, it } from "vitest";
import type { ModelLoad } from "../api/client";
import {
  agentStatus,
  compactingPrefill,
  loadForChat,
  modelLoadStatus,
  planWaitingStatus,
  stopNote,
} from "./status";
import { type TranscriptMessage, applyEvent } from "./transcript";

function asst(over: Partial<TranscriptMessage> = {}): TranscriptMessage {
  return {
    role: "assistant",
    text: "",
    tools: [],
    views: [],
    streaming: true,
    reasoning: "",
    thinking: false,
    ...over,
  };
}
const USER: TranscriptMessage = {
  role: "user",
  text: "hi",
  tools: [],
  views: [],
  streaming: false,
  reasoning: "",
  thinking: false,
};

describe("planWaitingStatus", () => {
  it("carries the countdown on emphasis as a between-steps waiting status", () => {
    expect(planWaitingStatus("0:54")).toEqual({
      kind: "waiting",
      label: "Starting next step in",
      emphasis: "0:54",
    });
  });
});

describe("modelLoadStatus", () => {
  it("names the model, its fraction, and the load's own start", () => {
    expect(modelLoadStatus("gpt-oss-120b", 0.43, 1000)).toEqual({
      kind: "loading",
      label: "Loading",
      emphasis: "gpt-oss-120b",
      percent: 0.43,
      sinceMs: 1000,
    });
  });

  it("names the prompt, not the model, once the model is already on the box", () => {
    // A prefill is a different wait with a different cause. "Loading gpt-oss-120b" answers
    // "why is nothing happening" while the weights are still arriving; once they have
    // arrived the model's name explains nothing and the prompt is the thing being eaten.
    expect(modelLoadStatus("gpt-oss-120b", 0.6, 1000, "prefill")).toEqual({
      kind: "loading",
      label: "Reading",
      emphasis: "your prompt",
      percent: 0.6,
      sinceMs: 1000,
    });
  });

  it("names what the box is actually reading once a tool has returned", () => {
    // The owner watched "Reading your prompt" through a 33 s wait that was the box eating a
    // web page it had just fetched — their prompt was in the KV cache and cost nothing. The
    // box says what it is reading; the line repeats it rather than guessing.
    expect(
      modelLoadStatus("gpt-oss-120b", 0.45, 1000, "prefill", "what web_fetch returned"),
    ).toEqual({
      kind: "loading",
      label: "Reading",
      emphasis: "what web_fetch returned",
      percent: 0.45,
      sinceMs: 1000,
    });
  });

  it("falls back to the prompt when the box names nothing", () => {
    // An older box sends no phrase at all, and must not render "Reading" with a blank after it.
    expect(modelLoadStatus("gpt-oss-120b", null, 1000, "prefill", null).emphasis).toBe(
      "your prompt",
    );
  });

  it("names a compacted chat's first read as the compaction", () => {
    // A turn whose render moved the replay floor re-reads most of the chat — minutes on a long
    // one (measured: 99k tokens, ~5½ min). "Reading your prompt" made that look like a hang.
    expect(modelLoadStatus("flash", 0.3, 1000, "prefill", "your prompt", true)).toEqual({
      kind: "loading",
      label: "Compacting",
      emphasis: "a long chat",
      percent: 0.3,
      sinceMs: 1000,
    });
    // It names a prefill only: a model still loading is still a load.
    expect(modelLoadStatus("flash", 0.3, 1000, "model_load", null, true).label).toBe("Loading");
  });

  it("carries a null fraction through rather than inventing a zero", () => {
    // A gateway build that prints no parseable progress is the ordinary case; "0%" on a
    // load that is halfway through reads as stuck.
    expect(modelLoadStatus("qwen35", null, 1000).percent).toBeNull();
  });
});

describe("agentStatus", () => {
  it("is null when idle (no turn, or the last message is the user's)", () => {
    expect(agentStatus([])).toBeNull();
    expect(agentStatus([USER])).toBeNull();
  });

  it("reads as thinking before any text or tool arrives", () => {
    expect(agentStatus([USER, asst()])).toEqual({
      kind: "thinking",
      label: "Thinking it through",
      turnKey: "#1",
    });
  });

  it("carries the turn's own start, so the line's count survives a remount", () => {
    expect(agentStatus([USER, asst({ startedAt: 1_000 })])?.turnStartedAt).toBe(1_000);
  });

  it("names a tool call still being written, with how long it has grown", () => {
    const s = agentStatus([
      USER,
      asst({ draftCall: { index: 0, name: "canvas", chars: 12_345, tail: "<div>", typed: 5 } }),
    ]);
    expect(s).toEqual({
      kind: "tool",
      label: "Writing",
      emphasis: "canvas · 12.3k chars",
      turnKey: "#1",
    });
  });

  it("says which call of the round is being written once others are whole", () => {
    const s = agentStatus([
      USER,
      asst({
        draftCall: {
          index: 2,
          name: "canvas",
          chars: 840,
          tail: "<div>",
          typed: 5,
          written: [
            { name: "canvas", chars: 9000 },
            { name: "canvas", chars: 7000 },
          ],
        },
      }),
    ]);
    expect(s).toMatchObject({ label: "Writing", emphasis: "canvas · 840 chars · call 3" });
  });

  it("names the in-flight tool with a friendly verb + object", () => {
    const s = agentStatus([USER, asst({ tools: [{ id: "c1", name: "search" }] })]);
    expect(s).toEqual({ kind: "tool", label: "Searching", emphasis: "your notes", turnKey: "#1" });
  });

  it("shows a multi-phase tool's live phase label instead of the generic verb", () => {
    const s = agentStatus([
      USER,
      asst({
        tools: [
          {
            id: "c1",
            name: "analyze_video",
            progress: { step: 12, total: 30, label: "Analyzing frame 12/30" },
          },
        ],
      }),
    ]);
    expect(s).toEqual({ kind: "tool", label: "Analyzing frame 12/30", turnKey: "#1" });
  });

  it("maps a connector lookup_* tool to its subject", () => {
    const s = agentStatus([USER, asst({ tools: [{ id: "c1", name: "lookup_medication" }] })]);
    expect(s).toEqual({ kind: "tool", label: "Checking", emphasis: "medication", turnKey: "#1" });
  });

  it("falls back to a generic for an unmapped tool", () => {
    const s = agentStatus([USER, asst({ tools: [{ id: "c1", name: "frobnicate" }] })]);
    expect(s).toEqual({ kind: "tool", label: "Using", emphasis: "frobnicate", turnKey: "#1" });
  });

  it("reads as answering once text streams and no tool is in flight", () => {
    const m = asst({ text: "Here", tools: [{ id: "c1", name: "search", ok: true }] });
    expect(agentStatus([USER, m])).toEqual({
      kind: "answering",
      label: "Writing the answer",
      turnKey: "#1",
    });
  });

  it("confirms a clean finish with the tool count", () => {
    const m = asst({
      streaming: false,
      stopReason: "end_turn",
      text: "done",
      tools: [
        { id: "c1", name: "search", ok: true },
        { id: "c2", name: "read_note", ok: true },
      ],
    });
    expect(agentStatus([USER, m])).toEqual({
      kind: "done",
      label: "Answered · 2 tools used",
      turnKey: "#1",
    });
  });

  it("says just 'Answered' when no tools were used", () => {
    const m = asst({ streaming: false, stopReason: "end_turn", text: "hi" });
    expect(agentStatus([USER, m])).toEqual({ kind: "done", label: "Answered", turnKey: "#1" });
  });

  it("surfaces guardrail/error stops", () => {
    const stop = (r: string) => agentStatus([USER, asst({ streaming: false, stopReason: r })]);
    expect(stop("budget")).toEqual({
      kind: "error",
      label: "Stopped — hit the budget",
      turnKey: "#1",
    });
    expect(stop("too_many_errors")).toEqual({
      kind: "error",
      label: "Stopped — tools kept failing",
      turnKey: "#1",
    });
    expect(stop("repetition")).toEqual({
      kind: "error",
      label: "Stopped — the model was repeating itself",
      turnKey: "#1",
    });
    expect(stop("max_tokens")).toEqual({
      kind: "error",
      label: "Stopped — ran out of room for one reply; ask it to continue",
      turnKey: "#1",
    });
    expect(stop("error")).toEqual({ kind: "error", label: "Something went wrong", turnKey: "#1" });
    expect(stop("context_overflow")).toEqual({
      kind: "error",
      label: "This model ran out of context — raise its window in Settings or start a new chat",
      turnKey: "#1",
    });
    expect(stop("kv_pool_busy")).toEqual({
      kind: "error",
      label: "The model's memory is busy — try again shortly",
      turnKey: "#1",
    });
  });

  it("reads an open question as waiting, neither an error nor an answer", () => {
    // `ask_owner` ends the turn deliberately: the note conversation has a question and
    // the next move is the owner's. Falling through to "Answered" would tell them the
    // agent was finished with them.
    const s = agentStatus([USER, asst({ streaming: false, stopReason: "awaiting_owner" })]);
    expect(s).toEqual({ kind: "waiting", label: "Waiting on your answer", turnKey: "#1" });
  });

  it("reads a turn that ended on a draft plan as waiting on approval", () => {
    const s = agentStatus([USER, asst({ streaming: false, stopReason: "awaiting_approval" })]);
    expect(s).toEqual({ kind: "waiting", label: "Waiting on your approval", turnKey: "#1" });
  });

  it("reads a user-initiated Stop as calm (a done register), not an error", () => {
    const s = agentStatus([USER, asst({ streaming: false, stopReason: "stopped" })]);
    expect(s).toEqual({ kind: "done", label: "Stopped", turnKey: "#1" });
  });

  it("tags each phase with a turn key that bumps as new turns are appended", () => {
    const done = asst({ streaming: false, stopReason: "end_turn", text: "a" });
    // Steady across a turn's phases; a fresh turn (user + assistant appended) bumps it.
    expect(agentStatus([USER, asst()])?.turnKey).toBe("#1");
    expect(agentStatus([USER, done, USER, asst()])?.turnKey).toBe("#3");
  });

  it("scopes the turn key by session so two conversations' same-index turns differ", () => {
    // The bug: the message-index alone collides — every conversation's first turn is
    // index 1 — so the status line (which persists across chat switches) failed to
    // re-anchor its timer and inherited the prior conversation's start time.
    const a = agentStatus([USER, asst()], "sess-A")?.turnKey;
    const b = agentStatus([USER, asst()], "sess-B")?.turnKey;
    expect(a).toBe("sess-A#1");
    expect(b).toBe("sess-B#1");
    expect(a).not.toBe(b);
  });
});

describe("compactingPrefill", () => {
  it("holds from the history_compacted event until the turn produces anything", () => {
    let ms: TranscriptMessage[] = [USER, asst()];
    expect(compactingPrefill(ms)).toBe(false);
    ms = applyEvent(ms, { type: "history_compacted" });
    expect(compactingPrefill(ms)).toBe(true);
    // The first round's read is over once anything streams: later reads are ordinary.
    expect(compactingPrefill(applyEvent(ms, { type: "reasoning_delta", text: "hm" }))).toBe(false);
    expect(compactingPrefill(applyEvent(ms, { type: "text_delta", text: "So" }))).toBe(false);
    expect(compactingPrefill(applyEvent(ms, { type: "done", stop_reason: "end_turn" }))).toBe(
      false,
    );
  });

  it("is off for a turn that did not compact, and for a settled one", () => {
    expect(compactingPrefill([USER, asst({ tools: [] })])).toBe(false);
    expect(compactingPrefill([USER, asst({ compacted: true, streaming: false })])).toBe(false);
    expect(compactingPrefill([USER])).toBe(false);
  });
});

describe("loadForChat", () => {
  // 05:01 on 2026-12-17: the music-video chat read "Reading what gmail_search returned" while
  // the 05:00 Email overview task read its search results. A prefill is one run's wait.
  const prefill = (ref?: string | null): ModelLoad => ({
    model: "qwen4-35b-a3b-q8e",
    at_ms: 1,
    percent: 0.8,
    kind: "prefill",
    reading: "what gmail_search returned",
    ...(ref === undefined ? {} : { ref }),
  });

  it("shows this chat's own prefill", () => {
    expect(loadForChat(prefill("chat:s1"), "s1")).toEqual(prefill("chat:s1"));
  });

  it("hides another run's prefill", () => {
    expect(loadForChat(prefill("task:t1"), "s1")).toBeNull();
    // A helper that began reading later holds the newest row; the chat keeps its own line.
    const both = { ...prefill("chat:helper"), others: [prefill("task:t1"), prefill("chat:s1")] };
    expect(loadForChat(both, "s1")).toEqual(prefill("chat:s1"));
    expect(loadForChat(both, "elsewhere")).toBeNull();
    expect(loadForChat(prefill("chat:s2"), "s1")).toBeNull();
    expect(loadForChat(prefill(null), "s1")).toBeNull();
    expect(loadForChat(prefill("chat:s1"), undefined)).toBeNull();
  });

  it("keeps a model load box-wide, since nothing moves until it lands", () => {
    const loading: ModelLoad = {
      model: "gpt-oss-120b",
      at_ms: 1,
      percent: 0.4,
      kind: "model_load",
    };
    expect(loadForChat(loading, "s1")).toBe(loading);
  });

  it("shows an older box's unnamed prefill as before", () => {
    expect(loadForChat(prefill(), "s1")).toEqual(prefill());
  });

  it("is null with no load", () => {
    expect(loadForChat(null, "s1")).toBeNull();
    expect(loadForChat(undefined, "s1")).toBeNull();
  });
});

describe("stopNote", () => {
  it("names a failure the turn ended on, so the turn itself can say it", () => {
    expect(stopNote("kv_pool_busy")).toMatch(/memory is busy/);
    expect(stopNote("error")).toBe("Something went wrong");
    expect(stopNote("turn_timeout")).toMatch(/time limit/);
  });

  it("says nothing for a finish, a Stop, or a loop its own note reports", () => {
    for (const r of [undefined, "end_turn", "stopped", "repetition", "refused", "disconnected"]) {
      expect(stopNote(r)).toBeNull();
    }
  });
});
