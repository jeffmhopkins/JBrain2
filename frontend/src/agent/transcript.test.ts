import { describe, expect, it } from "vitest";
import {
  DRAFT_TAIL_CHARS,
  type FootSection,
  type TranscriptMessage,
  addWaitingNote,
  applyEvent,
  carryUnreadNotes,
  endStream,
  nextAutoSection,
  reconcileFoot,
  streamingAssistant,
  takeUnreadNotes,
} from "./transcript";
import type { ChatEvent } from "./types";

function streaming(): TranscriptMessage {
  return {
    role: "assistant",
    text: "",
    tools: [],
    views: [],
    streaming: true,
    reasoning: "",
    thinking: false,
  };
}

describe("applyEvent reducer", () => {
  it("stamps the turn's total wall time, send → settle, once", () => {
    let ms: TranscriptMessage[] = [streamingAssistant(1_000)];
    ms = applyEvent(ms, { type: "text_delta", text: "hi" }, 50_000);
    expect(ms[0]?.elapsedMs).toBeUndefined(); // nothing while it streams
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" }, 113_000);
    expect(ms[0]?.elapsedMs).toBe(112_000);
    // A late duplicate settle can't stretch it.
    ms = endStream(ms, "stopped", 900_000);
    expect(ms[0]?.elapsedMs).toBe(112_000);
  });

  it("stamps no total for a bubble with no known start, and never a negative one", () => {
    const none = applyEvent([streaming()], { type: "done", stop_reason: "end_turn" }, 5_000);
    expect(none[0]?.elapsedMs).toBeUndefined();
    const skew = endStream([streamingAssistant(10_000)], "error", 9_000);
    expect(skew[0]?.elapsedMs).toBe(0);
  });

  it("accumulates text, pairs a tool result to its call, and closes on done", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "let me " });
    ms = applyEvent(ms, { type: "text_delta", text: "check" });
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "search", arguments: {} });
    ms = applyEvent(ms, { type: "tool_result", tool_call_id: "c1", ok: true, summary: "found 3" });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    const turn = ms[0];
    expect(turn?.text).toBe("let me check");
    // textOffset 12 = the prose length ("let me check") when the call was made;
    // reasoningOffset 0 = no reasoning had streamed before it.
    expect(turn?.tools).toEqual([
      {
        id: "c1",
        name: "search",
        ok: true,
        summary: "found 3",
        sources: [],
        textOffset: 12,
        reasoningOffset: 0,
      },
    ]);
    expect(turn?.streaming).toBe(false);
    expect(turn?.stopReason).toBe("end_turn");
  });

  it("accumulates reasoning and tracks the live thinking phase", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "reasoning_delta", text: "let me " });
    ms = applyEvent(ms, { type: "reasoning_delta", text: "think" });
    // While only reasoning has arrived (no answer yet), the bubble is "thinking".
    expect(ms[0]?.reasoning).toBe("let me think");
    expect(ms[0]?.thinking).toBe(true);
    // The first answer token ends the thinking phase (collapse the disclosure).
    ms = applyEvent(ms, { type: "text_delta", text: "the answer" });
    expect(ms[0]?.thinking).toBe(false);
    expect(ms[0]?.reasoning).toBe("let me think");
    // Reasoning is never folded into the answer text.
    expect(ms[0]?.text).toBe("the answer");
  });

  it("re-opens thinking when reasoning resumes after answer text, keeping the text", () => {
    // Qwen Flash-Next interleaves: think, write, think again, write again. The answer so far
    // must stay on screen while the second thinking phase is live.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "reasoning_delta", text: "first thought" });
    ms = applyEvent(ms, { type: "text_delta", text: "Found two orders." });
    expect(ms[0]?.thinking).toBe(false);
    ms = applyEvent(ms, { type: "reasoning_delta", text: " which one?" });
    expect(ms[0]?.thinking).toBe(true);
    expect(ms[0]?.text).toBe("Found two orders.");
    ms = applyEvent(ms, { type: "text_delta", text: " The older one." });
    expect(ms[0]?.thinking).toBe(false);
    expect(ms[0]?.text).toBe("Found two orders. The older one.");
    expect(ms[0]?.reasoning).toBe("first thought which one?");
  });

  it("reclassifies a leaked tool-round tail from the answer into the thinking trace", () => {
    // The local (harmony) route streams a tool-call round's leaked analysis into the answer
    // live; a reasoning_reclassify then relocates it to the thinking disclosure. The answer
    // tail is removed and the text appended to the reasoning, leaving the bubble "thinking".
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "analysis: " });
    ms = applyEvent(ms, { type: "text_delta", text: "now call search." });
    expect(ms[0]?.text).toBe("analysis: now call search.");
    ms = applyEvent(ms, { type: "reasoning_reclassify", text: "analysis: now call search." });
    expect(ms[0]?.text).toBe("");
    expect(ms[0]?.reasoning).toBe("analysis: now call search.");
    expect(ms[0]?.thinking).toBe(true);
    // The genuine final answer then streams into the (now clean) answer bubble.
    ms = applyEvent(ms, { type: "text_delta", text: "the real answer" });
    expect(ms[0]?.text).toBe("the real answer");
    expect(ms[0]?.reasoning).toBe("analysis: now call search.");
  });

  it("shows a tool call's arguments as they are written, until the call lands", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "reasoning_delta", text: "plan" });
    ms = applyEvent(ms, {
      type: "tool_call_delta",
      index: 0,
      name: "canvas",
      text: '{"html": "<h1>',
      chars: 14,
    });
    ms = applyEvent(ms, { type: "tool_call_delta", index: 0, name: "", text: "Hi", chars: 16 });
    expect(ms[0]?.draftCall).toEqual({
      index: 0,
      name: "canvas",
      chars: 16,
      tail: '{"html": "<h1>Hi',
      typed: 16,
    });
    // The draft leaves the thinking state alone (the reasoning before it set it).
    expect(ms[0]?.thinking).toBe(true);
    // A second call in the round goes on in the same window, under its name.
    ms = applyEvent(ms, { type: "tool_call_delta", index: 1, name: "show", text: "{", chars: 1 });
    expect(ms[0]?.draftCall).toEqual({
      index: 1,
      name: "show",
      chars: 1,
      tail: '{"html": "<h1>Hi\n\n· show\n{',
      typed: 26,
      written: [{ name: "canvas", chars: 16 }],
    });
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "canvas", arguments: {} });
    expect(ms[0]?.draftCall).toBeUndefined();
  });

  it("counts each looped round and drops its draft call", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call_delta", index: 0, name: "plan", text: "{", chars: 1 });
    ms = applyEvent(ms, { type: "loop_stopped", retrying: true });
    expect(ms[0]?.loops).toBe(1);
    expect(ms[0]?.draftCall).toBeUndefined();
    ms = applyEvent(ms, { type: "loop_stopped", retrying: false });
    expect(ms[0]?.loops).toBe(2);
    expect(ms[0]?.loopCause).toBe("repetition");
    expect(ms[0]?.loopGaveUp).toBe(true);
  });

  it("keeps why a round was stopped", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "loop_stopped", retrying: true, cause: "cut_off" });
    expect(ms[0]?.loopCause).toBe("cut_off");
    expect(ms[0]?.loopGaveUp).toBe(false);
  });

  it("drops a draft call when the round turns out to be an answer", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call_delta", index: 0, name: "canvas", text: "{", chars: 1 });
    ms = applyEvent(ms, { type: "text_delta", text: "Here it is." });
    expect(ms[0]?.draftCall).toBeUndefined();
  });

  it("keeps only a bounded tail of a runaway argument, with its true length", () => {
    let ms: TranscriptMessage[] = [streaming()];
    const step = 1000;
    const tails: string[] = [];
    for (let i = 1; i <= 50; i++) {
      ms = applyEvent(ms, {
        type: "tool_call_delta",
        index: 0,
        name: "canvas",
        text: "x".repeat(step),
        chars: i * step,
      });
      tails.push(ms[0]?.draftCall?.tail ?? "");
    }
    expect(ms[0]?.draftCall?.chars).toBe(50 * step);
    // The typed count keeps counting past the trim, so the reveal paces only the newest slice.
    expect(ms[0]?.draftCall?.typed).toBe(50 * step);
    const tail = ms[0]?.draftCall?.tail ?? "";
    expect(tail.length).toBeLessThanOrEqual(DRAFT_TAIL_CHARS);
    // The kept text's front moves in rare big jumps, not on every delta: most deltas only
    // add to its end, so the preview window scrolls rather than rewraps.
    const grew = tails.filter((t, i) => i > 0 && t.startsWith(tails[i - 1] ?? "\0")).length;
    expect(grew).toBeGreaterThan(40);
    // A call cut off mid-write (Stop) never lands; settling the turn clears it.
    ms = applyEvent(ms, { type: "done", stop_reason: "stopped" });
    expect(ms[0]?.draftCall).toBeUndefined();
  });

  it("writes a round's next call on in the same draft window", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_call_delta",
      index: 0,
      name: "generate_image",
      text: '{"prompt":"a dragon"}',
      chars: 21,
    });
    ms = applyEvent(ms, {
      type: "tool_call_delta",
      index: 1,
      name: "generate_music",
      text: '{"lyrics":"la',
      chars: 13,
    });
    expect(ms[0]?.draftCall).toMatchObject({ index: 1, name: "generate_music", chars: 13 });
    expect(ms[0]?.draftCall?.tail).toBe('{"prompt":"a dragon"}\n\n· generate_music\n{"lyrics":"la');
  });

  it("keeps a line for every call of the round already written", () => {
    // Four calls written back to back: the header named only the newest, so each looked like
    // it wiped the one before (owner, 2026-12-20).
    let ms: TranscriptMessage[] = [streaming()];
    for (const [index, name] of ["canvas", "canvas", "web_search", "canvas"].entries()) {
      ms = applyEvent(ms, { type: "tool_call_delta", index, name, text: "{", chars: 1 });
      ms = applyEvent(ms, { type: "tool_call_delta", index, name: "", text: "ab", chars: 3 });
    }
    expect(ms[0]?.draftCall).toMatchObject({ index: 3, name: "canvas", chars: 3 });
    expect(ms[0]?.draftCall?.written).toEqual([
      { name: "canvas", chars: 3 },
      { name: "canvas", chars: 3 },
      { name: "web_search", chars: 3 },
    ]);
  });

  it("starts a trimmed draft on a line the argument began", () => {
    const line = `${"a".repeat(99)}\\n`;
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_call_delta",
      index: 0,
      name: "canvas",
      text: `zz${line.repeat(300)}`,
      chars: 30_002,
    });
    const tail = ms[0]?.draftCall?.tail ?? "";
    expect(tail.startsWith("a")).toBe(true);
    expect(tail.length).toBeLessThanOrEqual(DRAFT_TAIL_CHARS / 2);
  });

  it("records each tool's reasoning offset so it interleaves into the thinking trace", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "reasoning_delta", text: "first" });
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "search", arguments: {} });
    ms = applyEvent(ms, { type: "reasoning_delta", text: " then more" });
    ms = applyEvent(ms, { type: "tool_call", id: "c2", name: "read_note", arguments: {} });
    // Each call's offset is the reasoning length at the moment it ran — the split point
    // the "Thinking" disclosure weaves the tool into.
    expect(ms[0]?.tools[0]?.reasoningOffset).toBe("first".length);
    expect(ms[0]?.tools[1]?.reasoningOffset).toBe("first then more".length);
  });

  it("stops thinking when a reasoning-only turn settles", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "reasoning_delta", text: "hmm" });
    expect(ms[0]?.thinking).toBe(true);
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    expect(ms[0]?.thinking).toBe(false);
  });

  it("keeps a tool call's non-empty arguments, but omits an empty object", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_call",
      id: "c1",
      name: "search",
      arguments: { query: "born", limit: 8 },
    });
    ms = applyEvent(ms, { type: "tool_call", id: "c2", name: "recall", arguments: {} });
    expect(ms[0]?.tools[0]?.args).toEqual({ query: "born", limit: 8 });
    expect(ms[0]?.tools[1]).not.toHaveProperty("args");
  });

  it("collects tool_view payloads in order", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_view",
      tool_call_id: "c1",
      view: { view: "stat_block", surface: "inline", data: { value: "1" }, refs: [] },
    });
    expect(ms[0]?.views).toHaveLength(1);
  });

  it("puts a STEP view on its own call, not in the turn's view list", () => {
    // `code_run` is the working, not the answer: it belongs in the step the owner opens to
    // check a number, and the bubble filters the same set out the other side. Keyed by
    // tool_call_id, so a turn with two runs puts each listing on its own step.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_call",
      id: "c1",
      name: "run_python",
      arguments: { code: "1+1" },
    });
    ms = applyEvent(ms, {
      type: "tool_view",
      tool_call_id: "c1",
      view: { view: "code_run", surface: "inline", data: { code: "1+1" }, refs: [] },
    });
    expect(ms[0]?.views).toHaveLength(0);
    expect(ms[0]?.tools.find((t) => t.id === "c1")?.view?.view).toBe("code_run");
  });

  it("supersedes the subagent_synthesis roster instead of stacking each update", () => {
    let ms: TranscriptMessage[] = [streaming()];
    const syn = (ran: number, tool_call_id = "sp1"): ChatEvent => ({
      type: "tool_view",
      tool_call_id,
      view: {
        view: "subagent_synthesis",
        surface: "inline",
        data: { ran, failed: 0, truncated: false, children: [] },
        refs: [],
      },
    });
    // The fan re-emits the roster as each child settles (ran 1 → 2), then once more as
    // the final result — three tool_view events for one fan.
    ms = applyEvent(ms, syn(1));
    ms = applyEvent(ms, syn(2));
    ms = applyEvent(ms, syn(2));
    // Only the latest survives — ONE card, not three (the bug was "1 of 1 / 2 of 2 / 2 of 2").
    expect(ms[0]?.views).toHaveLength(1);
    expect(ms[0]?.views[0]?.data.ran).toBe(2);
    // A second, distinct fan keeps its own card (keyed by tool_call_id).
    ms = applyEvent(ms, syn(1, "sp2"));
    expect(ms[0]?.views).toHaveLength(2);
  });

  it("ignores events when there is no live assistant turn", () => {
    const ms: TranscriptMessage[] = [
      {
        role: "user",
        text: "hi",
        tools: [],
        views: [],
        streaming: false,
        reasoning: "",
        thinking: false,
      },
    ];
    expect(applyEvent(ms, { type: "text_delta", text: "x" })).toBe(ms);
  });

  it("attaches a staged proposal from a tool result to its tool", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "propose_correction", arguments: {} });
    ms = applyEvent(ms, {
      type: "tool_result",
      tool_call_id: "c1",
      ok: true,
      summary: "staged",
      proposal: { proposal_id: "p1", kind: "correction" },
    });
    expect(ms[0]?.tools[0]?.proposal).toEqual({ proposal_id: "p1", kind: "correction" });
  });

  it("attaches resolved entities from a tool result to its tool", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "find_entity", arguments: {} });
    ms = applyEvent(ms, {
      type: "tool_result",
      tool_call_id: "c1",
      ok: true,
      summary: "1",
      entities: [{ kind: "entity", entity_id: "e1", label: "Odette", domain: "general" }],
    });
    expect(ms[0]?.tools[0]?.entities).toEqual([
      { kind: "entity", entity_id: "e1", label: "Odette", domain: "general" },
    ]);
  });

  it("attaches graph writes and the truncation flag from a tool result to its tool", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "assert_fact", arguments: {} });
    // Still in flight: nothing has been written yet, and nothing claims it has.
    expect(ms[0]?.tools[0]?.facts).toBeUndefined();
    ms = applyEvent(ms, {
      type: "tool_result",
      tool_call_id: "c1",
      ok: true,
      summary: "1 ok",
      facts: [
        {
          fact_id: "f1",
          label: "Me takes lisinopril",
          domain: "health",
          status: "written",
        },
      ],
      truncated: true,
    });
    expect(ms[0]?.tools[0]?.facts).toHaveLength(1);
    expect(ms[0]?.tools[0]?.facts?.[0]?.domain).toBe("health");
    expect(ms[0]?.tools[0]?.truncated).toBe(true);
  });

  it("lets a tool's recorded args replace the ones the model sent", () => {
    // R3f's third review, finding 1: the ask step the question block is built from carried
    // the model's raw arguments, and `ask_owner`'s question ids are minted server-side, so
    // the block posted positional ids the ledger had never held and every tapped answer
    // was dropped. The result event now carries what the tool recorded, and it WINS.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_call",
      id: "c1",
      name: "ask_owner",
      arguments: { questions: [{ question: "Which Sarah?" }] },
    });
    expect(ms[0]?.tools[0]?.args).toEqual({ questions: [{ question: "Which Sarah?" }] });
    ms = applyEvent(ms, {
      type: "tool_result",
      tool_call_id: "c1",
      ok: true,
      summary: "Recorded, one question.",
      args: { questions: [{ id: "q8f21ab03", question: "Which Sarah?" }] },
    });
    expect(ms[0]?.tools[0]?.args).toEqual({
      questions: [{ id: "q8f21ab03", question: "Which Sarah?" }],
    });
  });

  it("leaves a step's args alone when the tool recorded none of its own", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "tool_call",
      id: "c1",
      name: "search_notes",
      arguments: { query: "sarah" },
    });
    ms = applyEvent(ms, { type: "tool_result", tool_call_id: "c1", ok: true, summary: "3 hits" });
    expect(ms[0]?.tools[0]?.args).toEqual({ query: "sarah" });
  });

  it("attaches web sources (favicon citation chips) from a tool result to its tool", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "web_search", arguments: {} });
    ms = applyEvent(ms, {
      type: "tool_result",
      tool_call_id: "c1",
      ok: true,
      summary: "Web results:\n- A page\n  https://x.example/a",
      web_sources: [{ url: "https://x.example/a", title: "A page" }],
    });
    expect(ms[0]?.tools[0]?.webSources).toEqual([{ url: "https://x.example/a", title: "A page" }]);
  });

  it("attaches a reflexion verdict (ungrounded claims) to the settled turn", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "The roof needs replacing." });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    ms = applyEvent(ms, {
      type: "verdict",
      passed: false,
      score: 0.5,
      issues: ["claim not grounded in retrieved sources: The roof needs replacing."],
      ungrounded_claims: ["The roof needs replacing."],
    });
    expect(ms[0]?.verdict).toEqual({
      passed: false,
      score: 0.5,
      issues: ["claim not grounded in retrieved sources: The roof needs replacing."],
      ungroundedClaims: ["The roof needs replacing."],
      // No `kind` (an older server): sentences read as the grounding check.
      kind: "grounding",
    });
  });

  it("infers an untagged verdict's kind from its claims", () => {
    // An older server sent both checks without `kind`; its arithmetic claims are bare numbers.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "about 252.7 cm², $5,030.40 a check" });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    ms = applyEvent(ms, {
      type: "verdict",
      passed: false,
      score: 0,
      ungrounded_claims: ["252.7", "5,030.40"],
    });
    expect(ms[0]?.verdict?.kind).toBe("arithmetic");
  });

  it("carries an arithmetic verdict's kind onto the turn", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "about 252.7 cm²" });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    ms = applyEvent(ms, {
      type: "verdict",
      passed: false,
      score: 0,
      ungrounded_claims: ["252.7"],
      kind: "arithmetic",
    });
    expect(ms[0]?.verdict?.kind).toBe("arithmetic");
  });

  it("leaves a turn unflagged when no verdict arrives", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "All grounded." });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    expect(ms[0]?.verdict).toBeUndefined();
  });

  it("attaches a passing verdict without claims (nothing to flag)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    ms = applyEvent(ms, { type: "verdict", passed: true, score: 1 });
    expect(ms[0]?.verdict).toEqual({
      passed: true,
      score: 1,
      issues: [],
      ungroundedClaims: [],
      kind: "grounding",
    });
  });

  it("marks a turn answered from general knowledge (no retrieval)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "Jeff is a short form of Jeffrey." });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    ms = applyEvent(ms, { type: "general_knowledge" });
    expect(ms[0]?.generalKnowledge).toBe(true);
    // Neutral, not a verdict — the two never co-occur.
    expect(ms[0]?.verdict).toBeUndefined();
  });

  it("leaves a grounded turn unmarked (no general_knowledge event)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "text_delta", text: "Your name is Jeff." });
    ms = applyEvent(ms, { type: "done", stop_reason: "end_turn" });
    expect(ms[0]?.generalKnowledge).toBeUndefined();
  });

  it("attaches structured sources from a tool result to its tool", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "search", arguments: {} });
    ms = applyEvent(ms, {
      type: "tool_result",
      tool_call_id: "c1",
      ok: true,
      summary: "2 notes",
      sources: [
        { note_id: "n1", domain: "general", snippet: "born March" },
        { note_id: "n2", domain: "health", snippet: "albumin" },
      ],
    });
    expect(ms[0]?.tools[0]?.sources).toEqual([
      { noteId: "n1", domain: "general", text: "born March" },
      { noteId: "n2", domain: "health", text: "albumin" },
    ]);
  });

  it("tracks an image tool's live progress, then clears it when the result lands", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "g1", name: "generate_image", arguments: {} });
    ms = applyEvent(ms, { type: "tool_progress", tool_call_id: "g1", step: 5, total: 20 });
    // The first tick (no preview yet) records step/total only.
    expect(ms[0]?.tools[0]?.progress).toEqual({ step: 5, total: 20 });
    ms = applyEvent(ms, {
      type: "tool_progress",
      tool_call_id: "g1",
      step: 20,
      total: 20,
      preview: "data:image/jpeg;base64,AAA",
    });
    expect(ms[0]?.tools[0]?.progress).toEqual({
      step: 20,
      total: 20,
      preview: "data:image/jpeg;base64,AAA",
    });
    // The result settles the tool: the live progress drops, but the last preview frame
    // is carried as `preview` so the final image view can hold it until the full-res
    // image loads (no blank gap).
    ms = applyEvent(ms, { type: "tool_result", tool_call_id: "g1", ok: true, summary: "done" });
    expect(ms[0]?.tools[0]?.progress).toBeUndefined();
    expect(ms[0]?.tools[0]?.preview).toBe("data:image/jpeg;base64,AAA");
    expect(ms[0]?.tools[0]?.ok).toBe(true);
  });

  it("carries a multi-phase tool's text label into progress", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "v1", name: "analyze_video", arguments: {} });
    ms = applyEvent(ms, {
      type: "tool_progress",
      tool_call_id: "v1",
      step: 12,
      total: 30,
      label: "Analyzing frame 12/30",
    });
    expect(ms[0]?.tools[0]?.progress).toEqual({
      step: 12,
      total: 30,
      label: "Analyzing frame 12/30",
    });
  });

  it("carries a run's own phase list into progress (the briefing engine's stages)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "d1", name: "deep_research", arguments: {} });
    ms = applyEvent(ms, {
      type: "tool_progress",
      tool_call_id: "d1",
      step: 2,
      total: 0,
      label: "Reading 8 articles",
      phases: ["Gather", "Read", "Write"],
    });
    // The engine's own stage list rides along so the rail draws Gather/Read/Write, not the
    // pipeline's fixed eight.
    expect(ms[0]?.tools[0]?.progress).toEqual({
      step: 2,
      total: 0,
      label: "Reading 8 articles",
      phases: ["Gather", "Read", "Write"],
    });
  });

  it("appends a writer's deltas in order and clears them on a restart or a new step", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "d1", name: "deep_research", arguments: {} });
    const tick = (extra: Record<string, unknown>) =>
      applyEvent(ms, { type: "tool_progress", tool_call_id: "d1", step: 3, total: 0, ...extra });
    ms = tick({ reasoning_delta: "Let me " });
    ms = tick({ reasoning_delta: "think." });
    ms = tick({ preview_delta: "## Top" });
    ms = tick({ preview_delta: " stories" });
    expect(ms[0]?.tools[0]?.progress).toEqual({
      step: 3,
      total: 0,
      reasoning: "Let me think.",
      preview: "## Top stories",
    });
    // The repair pass writes again from nothing.
    ms = tick({ restart: true, preview_delta: "## Again" });
    expect(ms[0]?.tools[0]?.progress).toEqual({ step: 3, total: 0, preview: "## Again" });
    ms = applyEvent(ms, { type: "tool_progress", tool_call_id: "d1", step: 4, total: 0 });
    expect(ms[0]?.tools[0]?.progress).toEqual({ step: 4, total: 0 });
  });

  it("ignores progress for an unknown tool call", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_progress", tool_call_id: "ghost", step: 1, total: 4 });
    expect(ms[0]?.tools).toEqual([]);
  });

  it("folds jerv's direction into a helper's work, and leaves its own talk to its steps", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    const note = (kind: "message" | "question", text: string) =>
      applyEvent(ms, {
        type: "subagent_note",
        tool_call_id: "c1",
        child_id: "k1",
        kind,
        text,
        to: "",
      });
    // Its question already arrived as its own `ask_jerv` step, so the note adds nothing.
    expect(note("question", "Indoor?")[0]?.tools[0]?.fan?.children[0]?.liveTrace).toBeUndefined();
    ms = note("message", "Outdoor only.");
    expect(ms[0]?.tools[0]?.fan?.children[0]?.liveTrace).toEqual([
      { kind: "tool", name: "message_helper", arg: "Outdoor only.", ok: true },
    ]);
  });

  it("folds a sub-agent fan onto its spawn tool call (spawned → progress → done)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    ms = applyEvent(ms, {
      type: "subagent_progress",
      tool_call_id: "c1",
      child_id: "k1",
      phase: "researching",
      step: 2,
      tree_spent: 300,
      tree_budget: 1200,
    });
    ms = applyEvent(ms, {
      type: "subagent_done",
      tool_call_id: "c1",
      child_id: "k1",
      ok: true,
      stop_reason: "end_turn",
      summary: "3 tiers",
      tree_spent: 500,
      tree_budget: 1200,
    });
    const fan = ms[0]?.tools[0]?.fan;
    expect(fan?.treeSpent).toBe(500);
    expect(fan?.treeBudget).toBe(1200);
    expect(fan?.children).toEqual([
      {
        childId: "k1",
        persona: "research",
        label: "Pricing",
        depth: 1,
        phase: "end_turn",
        status: "done",
        step: 2,
        stopReason: "end_turn",
        summary: "3 tiers",
        wave: 0,
        fedFrom: [],
      },
    ]);
  });

  it("keeps what a builder's running tool reports until the tool returns", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    const tick = (activity?: string) =>
      applyEvent(ms, {
        type: "subagent_progress",
        tool_call_id: "c1",
        child_id: "k1",
        phase: "building",
        step: 3,
        tree_spent: 0,
        tree_budget: 0,
        ...(activity === undefined ? {} : { activity }),
      });
    ms = tick("Queued 2nd for a render");
    expect(ms[0]?.tools[0]?.fan?.children[0]?.activity).toBe("Queued 2nd for a render");
    ms = tick("Rendering 40%");
    expect(ms[0]?.tools[0]?.fan?.children[0]?.activity).toBe("Rendering 40%");
    const done = applyEvent(ms, {
      type: "subagent_tool",
      tool_call_id: "c1",
      child_id: "k1",
      name: "generate_image",
      arg: "a fox",
      ok: true,
    });
    expect(done[0]?.tools[0]?.fan?.children[0]?.activity).toBeUndefined();
    // A step tick from an older box, with no activity, clears it too.
    expect(tick()[0]?.tools[0]?.fan?.children[0]?.activity).toBeUndefined();
  });

  it("folds a sub-agent's live context fill onto its child (the per-row meter)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    ms = applyEvent(ms, {
      type: "subagent_usage",
      tool_call_id: "c1",
      child_id: "k1",
      used: 18_000,
      context_window: 131_072,
    });
    const child = ms[0]?.tools[0]?.fan?.children[0];
    expect(child?.usedTokens).toBe(18_000);
    expect(child?.contextWindow).toBe(131_072);
    // It updates context only — a usage tick must not disturb the child's phase/status.
    expect(child?.phase).toBe("queued");
  });

  it("accumulates a child's live answer and reasoning deltas onto its row", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    ms = applyEvent(ms, {
      type: "subagent_delta",
      tool_call_id: "c1",
      child_id: "k1",
      channel: "reasoning",
      text: "let me ",
    });
    ms = applyEvent(ms, {
      type: "subagent_delta",
      tool_call_id: "c1",
      child_id: "k1",
      channel: "reasoning",
      text: "search",
    });
    ms = applyEvent(ms, {
      type: "subagent_delta",
      tool_call_id: "c1",
      child_id: "k1",
      channel: "answer",
      text: "3 tiers",
    });
    const child = ms[0]?.tools[0]?.fan?.children[0];
    // Consecutive reasoning deltas coalesce into one trace run; the answer stays separate.
    expect(child?.liveTrace).toEqual([{ kind: "reasoning", text: "let me search" }]);
    expect(child?.liveText).toBe("3 tiers");
  });

  it("interleaves a child's tool calls into its trace at the point they occurred", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    // A reasoning run, then a search, then more reasoning, then a fetch — the trace keeps
    // them in arrival order so a tool call renders where it actually happened.
    ms = applyEvent(ms, {
      type: "subagent_delta",
      tool_call_id: "c1",
      child_id: "k1",
      channel: "reasoning",
      text: "let me look",
    });
    ms = applyEvent(ms, {
      type: "subagent_tool",
      tool_call_id: "c1",
      child_id: "k1",
      name: "web_search",
      arg: "pricing tiers",
      ok: true,
    });
    ms = applyEvent(ms, {
      type: "subagent_delta",
      tool_call_id: "c1",
      child_id: "k1",
      channel: "reasoning",
      text: "now the source",
    });
    ms = applyEvent(ms, {
      type: "subagent_tool",
      tool_call_id: "c1",
      child_id: "k1",
      name: "web_fetch",
      arg: "https://x.test",
      ok: false,
    });
    const page = { view: "generated_image", surface: "inline" as const, data: {}, refs: [] };
    ms = applyEvent(ms, {
      type: "subagent_tool",
      tool_call_id: "c1",
      child_id: "k1",
      name: "canvas",
      arg: "",
      ok: true,
      view: page,
    });
    expect(ms[0]?.tools[0]?.fan?.children[0]?.liveTrace).toEqual([
      { kind: "reasoning", text: "let me look" },
      { kind: "tool", name: "web_search", arg: "pricing tiers", ok: true },
      { kind: "reasoning", text: "now the source" },
      { kind: "tool", name: "web_fetch", arg: "https://x.test", ok: false },
      // A builder's card rides on the step that made it.
      { kind: "tool", name: "canvas", arg: "", ok: true, view: page },
    ]);
  });

  it("marks a failed child rose and is idempotent on a replayed spawn", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    const spawned = {
      type: "subagent_spawned" as const,
      tool_call_id: "c1",
      child_id: "k1",
      persona: "review",
      label: "Cross-check",
      depth: 1,
    };
    ms = applyEvent(ms, spawned);
    ms = applyEvent(ms, spawned); // reconnect replay — must not duplicate
    ms = applyEvent(ms, {
      type: "subagent_done",
      tool_call_id: "c1",
      child_id: "k1",
      ok: false,
      stop_reason: "error",
      summary: "ERROR: web_fetch timed out",
      tree_spent: 200,
      tree_budget: 1200,
    });
    const fan = ms[0]?.tools[0]?.fan;
    expect(fan?.children).toHaveLength(1);
    expect(fan?.children[0]?.status).toBe("failed");
  });

  it("settles a still-running child to canceled when the turn ends (Stop/cancel)", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    // The turn ends (a cancel cascades no per-child done) — the row must not stay "running".
    ms = applyEvent(ms, { type: "done", stop_reason: "stopped" });
    const c = ms[0]?.tools[0]?.fan?.children[0];
    expect(c?.status).toBe("failed");
    expect(c?.stopReason).toBe("cancelled");
  });

  it("ignores a subagent event for an unknown spawn call", () => {
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "ghost",
      child_id: "k1",
      persona: "research",
      label: "x",
      depth: 1,
    });
    expect(ms[0]?.tools).toEqual([]);
  });

  it("lazily materializes a child whose subagent_spawned never arrived (reconnect/evicted)", () => {
    // Fix #3: a subagent_progress whose subagent_spawned was missed (a reconnect that
    // resumed mid-fan, or a frame evicted from the live buffer) must NOT be dropped — it
    // creates a placeholder child under the spawn step instead of silently no-op'ing.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_progress",
      tool_call_id: "c1",
      child_id: "k1",
      phase: "reading",
      step: 4,
      tree_spent: 40,
      tree_budget: 100,
    });
    const child = ms[0]?.tools[0]?.fan?.children[0];
    // The placeholder carries the live progress; its persona/label are the stand-in until
    // a later subagent_spawned fills them in.
    expect(child?.childId).toBe("k1");
    expect(child?.status).toBe("running");
    expect(child?.phase).toBe("reading");
    expect(child?.step).toBe(4);
    expect(ms[0]?.tools[0]?.fan?.treeSpent).toBe(40);
  });

  it("materializes a child from a subagent_delta, then a late spawned upserts it", () => {
    // A delta arrives before the spawn frame (the evicted/reconnect case) — it creates the
    // placeholder and accumulates the live text; the LATE subagent_spawned then upserts the
    // real persona/label by child_id WITHOUT dropping the progress that already folded.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_delta",
      tool_call_id: "c1",
      child_id: "k1",
      channel: "answer",
      text: "partial child answer",
    });
    // Placeholder created, live text accumulated.
    expect(ms[0]?.tools[0]?.fan?.children).toHaveLength(1);
    expect(ms[0]?.tools[0]?.fan?.children[0]?.liveText).toBe("partial child answer");

    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "review",
      label: "Cross-check",
      depth: 1,
    });
    const child = ms[0]?.tools[0]?.fan?.children[0];
    // The same single row, now with its real persona/label — and its earlier liveText kept.
    expect(ms[0]?.tools[0]?.fan?.children).toHaveLength(1);
    expect(child?.persona).toBe("review");
    expect(child?.label).toBe("Cross-check");
    expect(child?.liveText).toBe("partial child answer");
  });

  it("does not reset a progressed child back to queued on a late spawned upsert", () => {
    // The upsert only resets phase→"queued" for a never-progressed row. A child that
    // already has a `step` (it's working) must not be dragged back to queued when its
    // (replayed/late) subagent_spawned lands.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    ms = applyEvent(ms, {
      type: "subagent_progress",
      tool_call_id: "c1",
      child_id: "k1",
      phase: "researching",
      step: 2,
      tree_spent: 10,
      tree_budget: 100,
    });
    ms = applyEvent(ms, {
      type: "subagent_spawned",
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    });
    const child = ms[0]?.tools[0]?.fan?.children[0];
    expect(child?.phase).toBe("researching"); // not dragged back to "queued"
    expect(child?.step).toBe(2);
    expect(child?.label).toBe("Pricing"); // but its real label did fill in
  });

  it("upserts a normal spawned-first child without duplicating it (idempotent reconnect)", () => {
    // The common case still holds: a child whose subagent_spawned arrives first, then a
    // replayed spawned (a stale-offset reconnect), upserts by child_id — one row, queued.
    let ms: TranscriptMessage[] = [streaming()];
    ms = applyEvent(ms, { type: "tool_call", id: "c1", name: "spawn_subagent", arguments: {} });
    const spawned = {
      type: "subagent_spawned" as const,
      tool_call_id: "c1",
      child_id: "k1",
      persona: "research",
      label: "Pricing",
      depth: 1,
    };
    ms = applyEvent(ms, spawned);
    ms = applyEvent(ms, spawned); // reconnect replay
    expect(ms[0]?.tools[0]?.fan?.children).toHaveLength(1);
    expect(ms[0]?.tools[0]?.fan?.children[0]?.phase).toBe("queued");
  });
});

describe("foot-strip auto-expand state machine", () => {
  const none: ReadonlySet<FootSection> = new Set();

  it("opens the trace on thinking and holds it until the turn settles", () => {
    // Owner 2026-12-21: no auto switch to Worked; the trace stays until settle.
    expect(nextAutoSection("think")).toBe("think");
    expect(nextAutoSection("settle")).toBe("none");
  });

  it("follows the auto target while the owner has touched nothing", () => {
    expect(reconcileFoot("none", "work", none)).toBe("work");
    expect(reconcileFoot("work", "think", none)).toBe("think");
    expect(reconcileFoot("think", "none", none)).toBe("none");
  });

  it("lets a section the owner toggled by hand win for the rest of the turn", () => {
    // Opened by hand: kept through a switch and through settling.
    expect(reconcileFoot("work", "think", new Set(["work"]))).toBe("work");
    expect(reconcileFoot("work", "none", new Set(["work"]))).toBe("work");
    // Closed by hand: never auto-opened again; an auto-opened other section still folds.
    expect(reconcileFoot("none", "work", new Set(["work"]))).toBe("none");
    expect(reconcileFoot("work", "think", new Set(["think"]))).toBe("none");
  });
});

describe("mid-turn messages", () => {
  const read = (id: string): ChatEvent => ({
    type: "owner_note_read",
    tool_call_id: "c1",
    notes: [{ id, text: `said ${id}`, sent_at: 1, read_at: 2 }],
  });

  it("waits, then turns read when jerv's step takes it", () => {
    let ms: TranscriptMessage[] = [streamingAssistant()];
    ms = addWaitingNote(ms, { id: "n1", text: "said n1", sentAt: 1000 });
    expect(ms.at(-1)?.notes).toEqual([{ id: "n1", text: "said n1", sentAt: 1000 }]);
    ms = applyEvent(ms, read("n1"));
    expect(ms.at(-1)?.notes).toEqual([
      { id: "n1", text: "said n1", sentAt: 1000, readAt: 2000, readOn: "c1" },
    ]);
    // The POST's answer landing after the read event does not add it twice.
    expect(addWaitingNote(ms, { id: "n1", text: "said n1", sentAt: 1000 })).toBe(ms);
  });

  it("takes a read event for a note this client never sent (another device's)", () => {
    const ms = applyEvent([streamingAssistant()], read("n9"));
    expect(ms.at(-1)?.notes?.map((n) => n.id)).toEqual(["n9"]);
  });

  it("takes only the unread notes off a settled turn", () => {
    let ms: TranscriptMessage[] = [streamingAssistant()];
    ms = addWaitingNote(ms, { id: "n1", text: "a", sentAt: 1 });
    ms = addWaitingNote(ms, { id: "n2", text: "b", sentAt: 2 });
    ms = applyEvent(ms, read("n1"));
    const [rest, unread] = takeUnreadNotes(ms);
    expect(unread.map((n) => n.id)).toEqual(["n2"]);
    expect(rest.at(-1)?.notes?.map((n) => n.id)).toEqual(["n1"]);
    const [again, none] = takeUnreadNotes(rest);
    expect(none).toEqual([]);
    expect(again).toBe(rest);
  });

  it("keeps unread notes when the buffer is replaced from the stored transcript", () => {
    let old: TranscriptMessage[] = [streamingAssistant()];
    old = addWaitingNote(old, { id: "n2", text: "b", sentAt: 2 });
    const stored: TranscriptMessage[] = [{ ...streamingAssistant(), streaming: false }];
    expect(
      carryUnreadNotes(stored, old)
        .at(-1)
        ?.notes?.map((n) => n.id),
    ).toEqual(["n2"]);
    expect(carryUnreadNotes(stored, [streamingAssistant()])).toBe(stored);
  });
});
