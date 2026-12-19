import { describe, expect, it } from "vitest";
import { findHelper, helperTranscript } from "./helperChat";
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
