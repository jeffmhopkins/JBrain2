import { describe, expect, it } from "vitest";
import { type TranscriptMessage, splitAtNotes } from "./transcript";

function turn(over: Partial<TranscriptMessage>): TranscriptMessage {
  return {
    role: "assistant",
    text: "",
    tools: [],
    views: [],
    streaming: false,
    reasoning: "",
    thinking: false,
    ...over,
  };
}

describe("splitAtNotes", () => {
  it("leaves a turn whole when no note was read on one of its steps", () => {
    const m = turn({ text: "hi", notes: [{ id: "a", text: "x", sentAt: 0 }] });
    expect(splitAtNotes(m)).toEqual([{ message: m, notes: m.notes }]);
  });

  it("cuts the turn where jerv read the note, the note between the two pieces", () => {
    const m = turn({
      text: "Starting.Stopping them.",
      reasoning: "plan|after",
      streaming: true,
      stopReason: "end_turn",
      tools: [
        { id: "c1", name: "spawn_subagent", textOffset: 9, reasoningOffset: 5 },
        { id: "c2", name: "wait_subagents", textOffset: 9, reasoningOffset: 5 },
        { id: "c3", name: "stop_helper", textOffset: 23, reasoningOffset: 11 },
      ],
      views: [
        { view: "a", surface: "inline", data: {}, refs: [], tool_call_id: "c1" },
        { view: "b", surface: "inline", data: {}, refs: [], tool_call_id: "c3" },
      ],
      notes: [
        { id: "n1", text: "stop all the helpers", sentAt: 0, readAt: 1, readOn: "c2" },
        { id: "n2", text: "and pets", sentAt: 2 },
      ],
    });
    const [head, tail] = splitAtNotes(m);
    expect(head?.message.text).toBe("Starting.");
    expect(head?.message.reasoning).toBe("plan|");
    expect(head?.message.tools.map((t) => t.id)).toEqual(["c1", "c2"]);
    expect(head?.message.views.map((v) => v.view)).toEqual(["a"]);
    expect(head?.message.streaming).toBe(false);
    expect(head?.message.stopReason).toBeUndefined();
    expect(head?.notes.map((n) => n.id)).toEqual(["n1"]);
    expect(tail?.message.text).toBe("Stopping them.");
    expect(tail?.message.reasoning).toBe("after");
    // The tail's steps point into the tail's own text and thinking.
    expect(tail?.message.tools).toMatchObject([{ id: "c3", textOffset: 14, reasoningOffset: 6 }]);
    expect(tail?.message.views.map((v) => v.view)).toEqual(["b"]);
    expect(tail?.message.streaming).toBe(true);
    expect(tail?.message.stopReason).toBe("end_turn");
    // The one still waiting stays at the turn's end.
    expect(tail?.notes.map((n) => n.id)).toEqual(["n2"]);
  });

  it("puts what jerv writes after reading the note on its newest step under the note", () => {
    const m = turn({
      text: "Working.Okay, stopping.",
      streaming: true,
      tools: [{ id: "c1", name: "wait_subagents", textOffset: 8 }],
      notes: [{ id: "n1", text: "stop", sentAt: 0, readAt: 1, readOn: "c1" }],
    });
    const [head, tail, ...rest] = splitAtNotes(m);
    expect(rest).toEqual([]);
    expect(head?.message.text).toBe("Working.");
    expect(head?.notes.map((n) => n.id)).toEqual(["n1"]);
    expect(tail?.message.text).toBe("Okay, stopping.");
    expect(tail?.message.tools).toEqual([]);
  });
});
