import { describe, expect, it } from "vitest";

import type { TurnPeek } from "../api/client";
import { foldPeek } from "./vitalsTurnLive";

const peek = (rounds: TurnPeek["rounds"]): TurnPeek => ({
  turn: "r1",
  running: true,
  activity: "chat",
  kind: "Chat",
  subject: "",
  ref: "",
  via: "",
  label: "assistant turn",
  asked: "",
  rounds,
  answer: null,
  writing: null,
  source: "live",
  calls: [],
  frames: 0,
});

describe("a turn's peek kept live from its stream", () => {
  it("grows the round being written, and opens the next one after its tool calls", () => {
    const started = new Map<string, number>();
    let p = peek([]);
    p = foldPeek(p, { type: "reasoning_delta", text: "Check " }, started, 0);
    p = foldPeek(p, { type: "reasoning_delta", text: "traffic." }, started, 0);
    p = foldPeek(
      p,
      { type: "tool_call", id: "t1", name: "route_time", arguments: { at: 5, to: "Rockledge" } },
      started,
      1000,
    );
    p = foldPeek(
      p,
      {
        type: "tool_result",
        tool_call_id: "t1",
        ok: true,
        summary: "long",
        result_brief: "24 min",
      },
      started,
      2500,
    );
    p = foldPeek(p, { type: "text_delta", text: "About 24 minutes." }, started, 3000);
    expect(p.rounds).toEqual([
      {
        reasoning: "Check traffic.",
        text: "",
        tools: [
          { id: "t1", name: "route_time", arg: "Rockledge", result: "24 min", ok: true, ms: 1500 },
        ],
      },
      { reasoning: "", text: "About 24 minutes.", tools: [] },
    ]);
    expect(foldPeek(p, { type: "done", stop_reason: "end_turn" }, started, 0).running).toBe(false);
  });

  it("moves a run the model wrote as words back into its thinking", () => {
    const p = foldPeek(
      peek([{ reasoning: "Hmm.", text: "So: let me check", tools: [] }]),
      { type: "reasoning_reclassify", text: " let me check" },
      new Map(),
      0,
    );
    expect(p.rounds[0]).toMatchObject({ reasoning: "Hmm. let me check", text: "So:" });
  });

  it("keeps a call the read already listed in its own round, not again in a new one", () => {
    // Read while the first of two calls ran: both are on record, the second's events follow.
    const tool = (id: string) => ({
      id,
      name: "web_fetch",
      arg: id,
      result: "",
      ok: null,
      ms: null,
    });
    const p = foldPeek(
      peek([{ reasoning: "Two pages.", text: "", tools: [tool("a"), tool("b")] }]),
      { type: "tool_call", id: "b", name: "web_fetch", arguments: { url: "b" } },
      new Map(),
      0,
    );
    expect(p.rounds).toHaveLength(1);
    expect(p.rounds[0]?.tools.map((t) => t.id)).toEqual(["a", "b"]);
  });
});
