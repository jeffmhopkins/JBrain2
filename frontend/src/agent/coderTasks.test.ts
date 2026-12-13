import { describe, expect, it } from "vitest";
import { coderTasks } from "./coderTasks";
import type { ToolActivity } from "./transcript";
import type { PlanEntry } from "./types";

const todo = (id: string, items: [string, PlanEntry["status"]][]): ToolActivity => ({
  id,
  name: "coder.other",
  ok: true,
  summary: JSON.stringify(items.map(([content, status]) => ({ content, status }))),
});
const run = (id: string, ok = true): ToolActivity => ({
  id,
  name: "coder.execute",
  ok,
  args: { title: id },
});

describe("coderTasks", () => {
  it("files each step under the item in progress when it ran", () => {
    const { tasks, loose, current } = coderTasks(
      [
        run("before"),
        todo("t1", [
          ["A", "in_progress"],
          ["B", "pending"],
        ]),
        run("a1"),
        run("a2", false),
        todo("t2", [
          ["A", "completed"],
          ["B", "in_progress"],
        ]),
        run("b1"),
      ],
      undefined,
    );
    expect(tasks.map((t) => [t.content, t.steps.map((s) => s.id), t.failed])).toEqual([
      ["A", ["a1", "a2"], 1],
      ["B", ["b1"], 0],
    ]);
    expect(loose.map((s) => s.id)).toEqual(["before"]);
    expect(current?.content).toBe("B");
  });

  it("carries the plan a turn began with, and keeps a dropped item's steps", () => {
    const prior: PlanEntry[] = [{ content: "A", status: "in_progress", priority: "medium" }];
    const carried = coderTasks([run("a1")], undefined, prior);
    expect(carried.tasks[0]?.steps.map((s) => s.id)).toEqual(["a1"]);
    // The plan event wins over the todo call, and an item it no longer names still counts.
    const plan: PlanEntry[] = [{ content: "Z", status: "pending", priority: "low" }];
    const dropped = coderTasks([run("a1")], plan, prior);
    expect(dropped.tasks.map((t) => t.content)).toEqual(["Z"]);
    expect(dropped.loose.map((s) => s.id)).toEqual(["a1"]);
  });

  it("reads a dash or an indent as a subtask", () => {
    const plan: PlanEntry[] = [
      { content: "Top", status: "pending", priority: "high" },
      { content: "- child", status: "pending", priority: "high" },
      { content: "  * deeper", status: "pending", priority: "high" },
    ];
    expect(coderTasks([], plan).tasks.map((t) => [t.content, t.sub])).toEqual([
      ["Top", false],
      ["child", true],
      ["deeper", true],
    ]);
  });
});
