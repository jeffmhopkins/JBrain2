import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ModelLoad } from "../api/client";
import { useReadUntilWritten, writtenMark } from "./liveRead";
import type { TranscriptMessage } from "./transcript";

const read = (at_ms: number, percent = 0.5): ModelLoad =>
  ({ model: "m", at_ms, percent, kind: "prefill" }) as ModelLoad;

const turn = (over: Partial<TranscriptMessage> = {}): TranscriptMessage[] => [
  {
    role: "user",
    text: "hi",
    tools: [],
    views: [],
    streaming: false,
    reasoning: "",
    thinking: false,
  },
  {
    role: "assistant",
    text: "",
    tools: [],
    views: [],
    streaming: true,
    reasoning: "",
    thinking: false,
    ...over,
  } as TranscriptMessage,
];

describe("useReadUntilWritten", () => {
  it("closes the read once the turn writes, and shows the next round's read", () => {
    const { result, rerender } = renderHook(({ load, msgs }) => useReadUntilWritten(load, msgs), {
      initialProps: { load: read(1), msgs: turn({ text: "earlier round" }) },
    });
    expect(result.current?.at_ms).toBe(1);
    rerender({ load: read(1, 0.8), msgs: turn({ text: "earlier round" }) });
    expect(result.current?.percent).toBe(0.8);

    // The first token lands before the box's next frame says the read is over.
    rerender({ load: read(1, 0.8), msgs: turn({ text: "earlier round", reasoning: "Let" }) });
    expect(result.current).toBeNull();

    // The next round's read starts later, after a tool result that came before it.
    rerender({ load: read(2, 0.1), msgs: turn({ text: "earlier round", reasoning: "Let me" }) });
    expect(result.current?.at_ms).toBe(2);
  });

  it("passes a model load and an absent read through", () => {
    const load = { model: "m", at_ms: 1, percent: 0.3, kind: "model_load" } as ModelLoad;
    const { result, rerender } = renderHook(({ l, msgs }) => useReadUntilWritten(l, msgs), {
      initialProps: { l: load as ModelLoad | null, msgs: turn() },
    });
    expect(result.current).toBe(load);
    rerender({ l: null, msgs: turn({ text: "x" }) });
    expect(result.current).toBeNull();
  });

  it("takes the turn's start as the baseline when the read showed before it", () => {
    const { result, rerender } = renderHook(({ msgs }) => useReadUntilWritten(read(1), msgs), {
      initialProps: { msgs: [] as TranscriptMessage[] },
    });
    expect(result.current).not.toBeNull();
    rerender({ msgs: turn() });
    expect(result.current).not.toBeNull();
    rerender({ msgs: turn({ tools: [{} as TranscriptMessage["tools"][number]] }) });
    expect(result.current).toBeNull();
  });
});

describe("useReadUntilWritten once closed", () => {
  it("stays closed when the turn settles before the box says the read is over", () => {
    const { result, rerender } = renderHook(({ msgs }) => useReadUntilWritten(read(1), msgs), {
      initialProps: { msgs: turn() },
    });
    rerender({ msgs: turn({ text: "Hi" }) });
    expect(result.current).toBeNull();
    rerender({ msgs: turn({ text: "Hi.", streaming: false }) });
    expect(result.current).toBeNull();
  });

  it("re-baselines across a reattach instead of closing on the restored turn", () => {
    const { result, rerender } = renderHook(({ msgs }) => useReadUntilWritten(read(1), msgs), {
      initialProps: { msgs: turn({ text: "abc" }) },
    });
    rerender({ msgs: turn({ text: "abc", streaming: false }) });
    rerender({ msgs: turn({ text: "ab" }) });
    expect(result.current).not.toBeNull();
    rerender({ msgs: turn({ text: "abcd" }) });
    expect(result.current).toBeNull();
  });
});

describe("writtenMark", () => {
  it("is null with no streaming turn", () => {
    expect(writtenMark([])).toBeNull();
    expect(writtenMark(turn({ streaming: false }))).toBeNull();
  });
});
