import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api/client";
import { summarizeFrames, useStreamFrameMeter } from "./frameMeter";

describe("summarizeFrames", () => {
  it("reads the typical frame, the slow tail and the count past 50 ms", () => {
    const gaps = [...Array(95).fill(16), ...Array(5).fill(80)];
    expect(summarizeFrames(gaps, 12)).toEqual({
      turns: 12,
      duration_ms: 1920,
      frames: 100,
      p50_ms: 16,
      p95_ms: 80,
      max_ms: 80,
      over_50ms: 5,
    });
  });

  it("says nothing about a reply too short to judge", () => {
    expect(summarizeFrames([16, 16, 16], 2)).toBeNull();
    expect(summarizeFrames([], 2)).toBeNull();
  });
});

describe("useStreamFrameMeter", () => {
  let queued: FrameRequestCallback[] = [];
  const frame = (at: number): void => {
    const due = queued;
    queued = [];
    for (const f of due) f(at);
  };
  beforeEach(() => {
    queued = [];
    vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => queued.push(f));
    vi.stubGlobal("cancelAnimationFrame", () => {
      queued = [];
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("reports once, when the reply ends, and leaves out the time the app was hidden", () => {
    const sent = vi.spyOn(api, "reportStreamFrames").mockResolvedValue(undefined);
    const { rerender } = renderHook(({ on, turns }) => useStreamFrameMeter(on, turns, "a"), {
      initialProps: { on: true, turns: 3 },
    });
    for (let t = 0; t <= 600; t += 20) frame(t);
    document.dispatchEvent(new Event("visibilitychange"));
    for (let t = 90_000; t <= 90_600; t += 20) frame(t);
    expect(sent).not.toHaveBeenCalled();
    rerender({ on: true, turns: 4 });
    rerender({ on: false, turns: 4 });
    expect(sent).toHaveBeenCalledTimes(1);
    expect(sent.mock.calls[0]?.[0]).toMatchObject({ turns: 4, duration_ms: 1200, max_ms: 20 });
    expect(queued).toEqual([]);
  });

  it("files each chat's reading under its own turn count when the owner switches", () => {
    const sent = vi.spyOn(api, "reportStreamFrames").mockResolvedValue(undefined);
    const { rerender } = renderHook(({ turns, id }) => useStreamFrameMeter(true, turns, id), {
      initialProps: { turns: 80, id: "a" },
    });
    for (let t = 0; t <= 1200; t += 20) frame(t);
    rerender({ turns: 2, id: "b" });
    for (let t = 5000; t <= 7000; t += 20) frame(t);
    rerender({ turns: 9, id: "c" });
    expect(sent.mock.calls.map(([r]) => [r.turns, r.duration_ms])).toEqual([
      [80, 1200],
      [2, 2000],
    ]);
  });

  it("asks for no frames while nothing streams", () => {
    renderHook(() => useStreamFrameMeter(false, 3, "a"));
    expect(queued).toEqual([]);
  });
});
