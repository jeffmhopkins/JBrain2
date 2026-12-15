// The three events only a Coder session's stream carries (CODER_SESSIONS_PLAN §7) — `plan`,
// `tool_call_patch` and the `diff` tool view — through the live reducer, the stored-turn
// hydrator, the step labels and the Worked grouping.

import { describe, expect, it } from "vitest";
import { groupSteps } from "./stepGroups";
import { coderTodos, stepLabel, toolStep } from "./toolSummary";
import { type TranscriptMessage, applyEvent, streamingAssistant } from "./transcript";
import type { ChatEvent, TranscriptTurn, ViewPayload } from "./types";
import { fromTurn } from "./useFullBrain";

function diff(path: string, added = 1, removed = 0): ViewPayload {
  return {
    view: "diff",
    surface: "inline",
    refs: [],
    data: { path, diff: "@@ -1 +1 @@\n-a\n+b\n", added, removed, truncated: false },
  };
}

function run(events: ChatEvent[]): TranscriptMessage {
  let ms: TranscriptMessage[] = [streamingAssistant(0)];
  for (const e of events) ms = applyEvent(ms, e);
  return ms[0] as TranscriptMessage;
}

const call = (id: string, kind: string, locations: string[] = [], title = ""): ChatEvent => ({
  type: "tool_call",
  id,
  name: `coder.${kind}`,
  arguments: { title, locations },
});

describe("Coder events in the live reducer", () => {
  it("replaces the plan whole on each plan event", () => {
    const m = run([
      { type: "plan", entries: [{ content: "a", status: "pending", priority: "high" }] },
      {
        type: "plan",
        entries: [
          { content: "a", status: "completed", priority: "high" },
          { content: "b", status: "in_progress", priority: "low" },
        ],
      },
    ]);
    expect(m.plan?.map((e) => e.status)).toEqual(["completed", "in_progress"]);
  });

  it("relabels a running call in place by id, keeping what the patch leaves null", () => {
    const m = run([
      call("t1", "other", [], "Working"),
      call("t2", "execute", [], "ls"),
      { type: "tool_call_patch", id: "t1", name: "coder.read", arguments: null },
      {
        type: "tool_call_patch",
        id: "t2",
        name: null,
        arguments: { title: "pytest -q", locations: [] },
      },
      { type: "tool_result", tool_call_id: "t1", ok: true, summary: "" },
    ]);
    expect(m.tools.map((t) => t.name)).toEqual(["coder.read", "coder.execute"]);
    expect(m.tools[0]?.args).toEqual({ title: "Working", locations: [] });
    expect(m.tools[1]?.args).toEqual({ title: "pytest -q", locations: [] });
    expect(m.tools[0]?.ok).toBe(true);
  });

  it("collects an edit's diffs on its step, one per file, a later one for a path replacing it", () => {
    const m = run([
      call("e1", "edit", ["a.py", "b.py"]),
      { type: "tool_view", tool_call_id: "e1", view: diff("a.py", 1) },
      { type: "tool_view", tool_call_id: "e1", view: diff("b.py", 2) },
      { type: "tool_view", tool_call_id: "e1", view: diff("a.py", 5) },
    ]);
    expect(m.views).toEqual([]);
    expect(m.tools[0]?.view).toBeUndefined();
    expect(m.tools[0]?.diffs?.map((d) => [d.data.path, d.data.added])).toEqual([
      ["b.py", 2],
      ["a.py", 5],
    ]);
  });
});

describe("A Coder task call's subagent", () => {
  it("streams the child's steps and answer into the call's fan, then settles it", () => {
    const m = run([
      call("t1", "think", [], "Find the slot map"),
      {
        type: "subagent_spawned",
        tool_call_id: "t1",
        child_id: "ses_c",
        persona: "explore",
        label: "Find the slot map",
        depth: 1,
      },
      {
        type: "subagent_progress",
        tool_call_id: "t1",
        child_id: "ses_c",
        phase: "working",
        step: 0,
        tree_spent: 0,
        tree_budget: 0,
      },
      {
        type: "subagent_delta",
        tool_call_id: "t1",
        child_id: "ses_c",
        channel: "reasoning",
        text: "hm",
      },
      {
        type: "subagent_tool",
        tool_call_id: "t1",
        child_id: "ses_c",
        name: "read",
        arg: "a.py",
        ok: true,
      },
      {
        type: "subagent_delta",
        tool_call_id: "t1",
        child_id: "ses_c",
        channel: "answer",
        text: "here",
      },
      {
        type: "subagent_done",
        tool_call_id: "t1",
        child_id: "ses_c",
        ok: true,
        stop_reason: "done",
        summary: "here",
        tree_spent: 0,
        tree_budget: 0,
      },
    ]);
    const child = m.tools[0]?.fan?.children[0];
    expect(child).toMatchObject({ persona: "explore", status: "done", summary: "here" });
    expect(child?.liveTrace).toEqual([
      { kind: "reasoning", text: "hm" },
      { kind: "tool", name: "read", arg: "a.py", ok: true },
    ]);
  });
});

describe("Coder turns from storage", () => {
  it("puts a stored diff on its step and a snapshot's plan on the turn", () => {
    const turn: TranscriptTurn = {
      role: "assistant",
      content: "done",
      tools: [
        {
          id: "e1",
          name: "coder.edit",
          ok: true,
          args: { title: "", locations: ["a.py"] },
          sources: [],
          view: diff("a.py", 3, 1),
        },
      ],
      plan: [{ content: "x", status: "completed", priority: "medium" }],
    };
    const m = fromTurn(turn);
    expect(m.views).toEqual([]);
    expect(m.tools[0]?.diffs?.[0]?.data.path).toBe("a.py");
    expect(m.tools[0]?.view).toBeUndefined();
    expect(m.plan).toHaveLength(1);
  });

  it("puts every stored diff of an edit on its step, in order", () => {
    const turn: TranscriptTurn = {
      role: "assistant",
      content: "done",
      tools: [
        {
          id: "e1",
          name: "coder.edit",
          ok: true,
          args: { title: "", locations: ["a.py", "b.py"] },
          sources: [],
          diffs: [diff("a.py", 3, 1), diff("b.py", 2, 0)],
        },
      ],
      plan: null,
    };
    const m = fromTurn(turn);
    expect(m.tools[0]?.diffs?.map((d) => d.data.path)).toEqual(["a.py", "b.py"]);
    expect(m.plan).toBeUndefined();
  });

  it("still reads a turn stored before, whose last diff sat in `view`", () => {
    const turn: TranscriptTurn = {
      role: "assistant",
      content: "done",
      tools: [{ id: "e1", name: "coder.edit", ok: true, sources: [], view: diff("c.py", 1, 0) }],
    };
    expect(fromTurn(turn).tools[0]?.diffs?.map((d) => d.data.path)).toEqual(["c.py"]);
  });
});

describe("A Coder task call's subagents from storage", () => {
  it("rebuilds the fan, and a child stored mid-turn reads as stopped", () => {
    const m = fromTurn({
      role: "assistant",
      content: "ok",
      tools: [
        {
          id: "t1",
          name: "coder.think",
          ok: true,
          sources: [],
          fan: {
            children: [
              {
                child_id: "ses_a",
                persona: "explore",
                label: "Look",
                depth: 1,
                status: "done",
                step: 2,
                trace: [{ kind: "tool", name: "read", arg: "a.py", ok: true }],
                summary: "found",
              },
              { child_id: "ses_b", persona: "general", label: "Fix", depth: 1, status: "running" },
            ],
          },
        },
        { id: "t2", name: "coder.read", ok: true, sources: [] },
      ],
    } as TranscriptTurn);
    const [done, cut] = m.tools[0]?.fan?.children ?? [];
    expect(done).toMatchObject({ childId: "ses_a", status: "done", step: 2, summary: "found" });
    expect(done?.liveTrace).toEqual([{ kind: "tool", name: "read", arg: "a.py", ok: true }]);
    expect(cut).toMatchObject({ childId: "ses_b", status: "failed", phase: "stopped" });
    expect(cut?.liveTrace).toBeUndefined();
    expect(m.tools[1]?.fan).toBeUndefined();
  });

  it("keeps a child working when its step is still in flight (a live turn's snapshot)", () => {
    const m = fromTurn({
      role: "assistant",
      content: "",
      tools: [
        {
          id: "t1",
          name: "coder.think",
          ok: null,
          sources: [],
          fan: {
            children: [
              {
                child_id: "ses_a",
                persona: "explore",
                label: "Look",
                depth: 1,
                status: "running",
                answer: "so far",
              },
            ],
          },
        },
        { id: "t2", name: "coder.read", ok: true, sources: [], fan: {} },
      ],
    } as TranscriptTurn);
    expect(m.tools[0]?.fan?.children[0]).toMatchObject({
      status: "running",
      phase: "working",
      liveText: "so far",
    });
    expect(m.tools[1]?.fan).toBeUndefined();
  });
});

describe("Coder step labels", () => {
  it("names each ACP kind, counting files for the file kinds", () => {
    expect(stepLabel("coder.execute")).toBe("Ran a command");
    expect(stepLabel("coder.nope")).toBe("Took a step");
    // OpenCode compacting its context is one quiet row, not the reply.
    expect(stepLabel("coder.compact")).toBe("Summarized the conversation");
    const read = toolStep({
      id: "r",
      name: "coder.read",
      ok: true,
      args: { title: "Read", locations: ["src/a.py", "src/b.py", "c.py"] },
    });
    expect(read.label).toBe("Read 3 files");
    expect(read.inline).toBe("a.py, b.py, …");
    const run1 = toolStep({
      id: "x",
      name: "coder.execute",
      ok: true,
      args: { title: "pytest -q", locations: [] },
    });
    expect(run1.inline).toBe("pytest -q");
  });

  it("gives an edit its line totals as its result", () => {
    const step = toolStep({
      id: "e",
      name: "coder.edit",
      ok: true,
      args: { title: "", locations: ["a.py", "b.py"] },
      diffs: [diff("a.py", 5, 2), diff("b.py", 24, 0)],
    });
    expect(step.result).toBe("+29 −2");
    expect(step.diffs).toHaveLength(2);
  });

  it("folds two or more calls of one kind into a counted row", () => {
    const steps = [
      { id: "r1", name: "coder.read", locations: ["a/fetch.py"] },
      { id: "r2", name: "coder.read", locations: ["retry.py"] },
      { id: "x1", name: "coder.execute", locations: [] },
      { id: "e1", name: "coder.edit", locations: ["fetch.py"] },
      { id: "e2", name: "coder.edit", locations: ["test_fetch.py"] },
    ].map((s) =>
      toolStep({
        id: s.id,
        name: s.name,
        ok: true,
        args: { title: s.id, locations: s.locations },
        ...(s.name === "coder.edit" ? { diffs: [diff(s.locations[0] as string, 2, 1)] } : {}),
      }),
    );
    const items = groupSteps(steps);
    expect(items.map((i) => (i.kind === "group" ? i.label : i.step.label))).toEqual([
      "Read 2 files",
      "Ran a command",
      "Edited 2 files",
    ]);
    const edits = items[2];
    expect(edits?.kind === "group" && edits.arg).toBe("fetch.py, test_fetch.py");
    expect(edits?.kind === "group" && edits.result).toBe("+4 −2");
  });
});

describe("coderTodos", () => {
  it("reads only a well-formed todo list off a Coder call", () => {
    const ok = JSON.stringify([
      { content: "a", status: "completed", priority: "low" },
      { content: "b", status: "in_progress" },
    ]);
    expect(coderTodos("coder.other", ok)).toEqual([
      { content: "a", status: "completed", priority: "low" },
      { content: "b", status: "in_progress", priority: "medium" },
    ]);
    expect(coderTodos("search", ok)).toBeUndefined();
    expect(coderTodos("coder.other", undefined)).toBeUndefined();
    expect(coderTodos("coder.other", "[not json")).toBeUndefined();
    expect(coderTodos("coder.other", "[]")).toBeUndefined();
    expect(coderTodos("coder.other", "[1]")).toBeUndefined();
    expect(coderTodos("coder.other", '[{"status":"pending"}]')).toBeUndefined();
    expect(coderTodos("coder.other", '[{"content":"a","status":"later"}]')).toBeUndefined();
  });
});
