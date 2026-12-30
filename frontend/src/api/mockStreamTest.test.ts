import { describe, expect, it } from "vitest";

import { streamTestSteps } from "./mockStreamTest";

describe("the scripted stream-test turn", () => {
  const events = (msg: string) => streamTestSteps(msg).flatMap((s) => s.events);

  it("starts four helpers beside jerv, reads them, and ends", () => {
    const all = events("stream test");
    expect(all.filter((e) => e.type === "subagent_spawned")).toHaveLength(4);
    expect(all.filter((e) => e.type === "subagent_done")).toHaveLength(4);
    expect(all.some((e) => e.type === "tool_call" && e.name === "wait_subagents")).toBe(true);
    expect(all.at(-1)).toEqual({ type: "done", stop_reason: "end_turn" });
  });

  it("delivers the reply in quarter-second slices when asked", () => {
    const slices = streamTestSteps("stream test slices").filter((s) =>
      s.events.some((e) => e.type === "text_delta"),
    );
    expect(slices.every((s) => s.wait === 250)).toBe(true);
    const words = streamTestSteps("stream test").filter((s) =>
      s.events.some((e) => e.type === "text_delta"),
    );
    expect(words.length).toBeGreaterThan(slices.length * 20);
  });
});
