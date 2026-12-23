import { describe, expect, it } from "vitest";
import {
  findHelper,
  helperAnswer,
  helperBrief,
  helperTimeline,
  helperTranscript,
} from "./helperChat";
import type { SubagentChild, TranscriptMessage } from "./transcript";

function child(over: Partial<SubagentChild> = {}): SubagentChild {
  return {
    childId: "k1",
    persona: "research",
    label: "100m",
    depth: 1,
    phase: "researching",
    status: "running",
    ...over,
  };
}

describe("findHelper", () => {
  it("finds a child in any turn's fan, else null", () => {
    const msgs: TranscriptMessage[] = [
      {
        role: "assistant",
        text: "",
        tools: [
          { id: "t", name: "web_search" },
          {
            id: "sp",
            name: "spawn_subagent",
            fan: { children: [child()], treeSpent: 0, treeBudget: 0 },
          },
        ],
        views: [],
        streaming: true,
        reasoning: "",
        thinking: false,
      },
    ];
    expect(findHelper(msgs, "k1")?.label).toBe("100m");
    expect(findHelper(msgs, "nope")).toBeNull();
    expect(findHelper(undefined, "k1")).toBeNull();
  });
});

describe("helperTranscript", () => {
  it("places each step where it ran in the thinking and streams the answer", () => {
    const [m] = helperTranscript(
      child({
        liveTrace: [
          { kind: "reasoning", text: "Check the record. " },
          { kind: "tool", name: "web_search", arg: "100 m record", ok: true },
          { kind: "reasoning", text: "Now read it." },
          { kind: "tool", name: "web_fetch", arg: "https://x.org", ok: false },
        ],
        liveText: "Bolt, 9.58",
      }),
    );
    expect(m?.reasoning).toBe("Check the record. Now read it.");
    expect(m?.tools.map((t) => [t.name, t.args, t.ok, t.reasoningOffset])).toEqual([
      ["web_search", { query: "100 m record" }, true, 18],
      ["web_fetch", { url: "https://x.org" }, false, 30],
    ]);
    expect(m?.text).toBe("Bolt, 9.58");
    expect(m?.streaming).toBe(true);
    expect(m?.thinking).toBe(false);
  });

  it("shows a working builder's cards where its steps made them", () => {
    const page = { view: "generated_image", surface: "inline" as const, data: {}, refs: [] };
    const [m] = helperTranscript(
      child({
        liveTrace: [
          { kind: "tool", name: "pad_write", arg: "desk/a.html", ok: true },
          { kind: "tool", name: "canvas", arg: "", ok: true, view: page },
        ],
      }),
    );
    const id = m?.tools[1]?.id;
    expect(id).toBeTruthy();
    expect(m?.views).toEqual([{ ...page, tool_call_id: id }]);
  });

  it("keeps a step's own view (a code run) on its row, not among the cards", () => {
    const run = { view: "code_run", surface: "inline" as const, data: { ok: true }, refs: [] };
    const [m] = helperTranscript(
      child({ liveTrace: [{ kind: "tool", name: "run_python", arg: "", ok: true, view: run }] }),
    );
    expect(m?.views).toEqual([]);
    expect(m?.tools[0]?.view).toEqual(run);
  });

  it("keeps what it asked and what jerv told it, with their words", () => {
    const [m] = helperTranscript(
      child({
        liveTrace: [
          { kind: "tool", name: "ask_jerv", arg: "Indoor too?", ok: true },
          { kind: "tool", name: "message_helper", arg: "Outdoor only.", ok: true },
        ],
      }),
    );
    expect(m?.tools.map((t) => [t.name, t.args])).toEqual([
      ["ask_jerv", { question: "Indoor too?" }],
      ["message_helper", { text: "Outdoor only." }],
    ]);
  });

  it("thinks until an answer arrives, and settles on the summary", () => {
    expect(helperTranscript(child())[0]?.thinking).toBe(true);
    const [done] = helperTranscript(
      child({ status: "done", summary: "Bolt, 9.58.", stopReason: "end_turn", liveText: "Bol" }),
    );
    expect(done?.text).toBe("Bolt, 9.58.");
    expect(done?.streaming).toBe(false);
    expect(done?.stopReason).toBe("end_turn");
  });
});

function turn(over: Partial<TranscriptMessage> = {}): TranscriptMessage {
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

describe("helperBrief", () => {
  it("reads the brief of the task with this helper's label off the call that started it", () => {
    const msgs = [
      turn({
        tools: [
          {
            id: "sp",
            name: "spawn_subagent",
            args: {
              tasks: [
                { label: "other", brief: "Not this one." },
                { label: "100m", brief: "Find the 100m record." },
              ],
            },
            fan: { children: [child()], treeSpent: 0, treeBudget: 0 },
          },
        ],
      }),
    ];
    expect(helperBrief(msgs, "k1")).toBe("Find the 100m record.");
    expect(helperBrief(msgs, "nope")).toBeNull();
  });

  it("reads a reopened helper's brief by its place when its task names no label", () => {
    const msgs = [
      turn({
        tools: [
          {
            id: "sp",
            name: "spawn_subagent",
            args: { tasks: [{ reopen: "Proof", brief: "Fixed the caption." }] },
            fan: { children: [child({ label: "Proof recheck 1" })], treeSpent: 0, treeBudget: 0 },
          },
        ],
      }),
    ];
    expect(helperBrief(msgs, "k1")).toBe("Fixed the caption.");
  });

  it("names no brief when two tasks share the helper's label", () => {
    const tasks = [
      { label: "100m", brief: "First." },
      { label: "100m", brief: "Second." },
    ];
    const msgs = [
      turn({
        tools: [
          {
            id: "sp",
            name: "spawn_subagent",
            args: { tasks },
            fan: { children: [child()], treeSpent: 0, treeBudget: 0 },
          },
        ],
      }),
    ];
    expect(helperBrief(msgs, "k1")).toBeNull();
  });

  it("leads the live transcript with the brief as jerv's message", () => {
    const [lead, work] = helperTranscript(child(), "Find the 100m record.");
    expect(lead?.role).toBe("user");
    expect(lead?.text).toBe("Find the 100m record.");
    expect(work?.role).toBe("assistant");
    expect(helperTranscript(child(), null)).toHaveLength(1);
  });
});

describe("helperTimeline", () => {
  const m = turn({
    reasoning: "Plan the search.Weigh it.Wrap up.",
    thinking: true,
    tools: [
      { id: "a", name: "web_search", args: { query: "100m" }, reasoningOffset: 16 },
      { id: "b", name: "ask_jerv", args: { question: "Indoor too?" }, reasoningOffset: 16 },
      { id: "c", name: "message_helper", args: { text: "Outdoor only." }, reasoningOffset: 25 },
    ],
  });

  it("cuts the thinking at each call and pulls the crew's talk out as messages", () => {
    expect(helperTimeline(m).map((it) => it.kind)).toEqual([
      "think",
      "step",
      "said",
      "think",
      "said",
      "think",
    ]);
    const said = helperTimeline(m).filter((it) => it.kind === "said");
    expect(said).toEqual([
      expect.objectContaining({ from: "helper", verb: "asked jerv", text: "Indoor too?" }),
      expect.objectContaining({ from: "jerv", verb: "jerv says", text: "Outdoor only." }),
    ]);
  });

  it("marks only the last run of thinking live, and only while it thinks", () => {
    const live = helperTimeline(m).filter((it) => it.kind === "think" && it.live);
    expect(live).toHaveLength(1);
    expect(
      helperTimeline({ ...m, thinking: false }).some((it) => it.kind === "think" && it.live),
    ).toBe(false);
  });

  it("keeps a crew call with no words as a plain step", () => {
    const items = helperTimeline(turn({ tools: [{ id: "x", name: "ask_jerv", args: {} }] }));
    expect(items).toEqual([expect.objectContaining({ kind: "step" })]);
  });

  it("leaves the answer bubble its words and its non-crew steps", () => {
    const a = helperAnswer({ ...m, text: "9.58s." });
    expect(a.reasoning).toBe("");
    expect(a.thinking).toBe(false);
    expect(a.text).toBe("9.58s.");
    expect(a.tools.map((t) => t.id)).toEqual(["a"]);
  });
});
