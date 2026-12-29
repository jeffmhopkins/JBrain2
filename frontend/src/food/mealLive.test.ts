import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { RETRY_MS, foldLive, shownText, useMealLive } from "./mealLive";
import type { MealLiveEvent } from "./types";

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("foldLive", () => {
  const start = foldLive({ run: null, text: "" }, { type: "snapshot", run: 2, text: "Two" });

  it("starts from the snapshot and appends at its offset", () => {
    expect(start).toEqual({ run: 2, text: "Two" });
    const next = foldLive(start, { type: "delta", run: 2, offset: 3, text: " eggs" });
    expect(next.text).toBe("Two eggs");
  });

  it("ignores a repeat, a gap and another run", () => {
    const held = { run: 2, text: "Two eggs" };
    expect(foldLive(held, { type: "delta", run: 2, offset: 0, text: "Two" })).toBe(held);
    expect(foldLive(held, { type: "delta", run: 2, offset: 20, text: "later" })).toBe(held);
    expect(foldLive(held, { type: "delta", run: 3, offset: 8, text: " x" })).toBe(held);
  });

  it("takes the overlap of a slice that starts inside what it holds", () => {
    const held = { run: 2, text: "Two eg" };
    expect(foldLive(held, { type: "delta", run: 2, offset: 4, text: "eggs" }).text).toBe(
      "Two eggs",
    );
  });

  it("keeps a reconnect's shorter snapshot of the same run from erasing text", () => {
    const held = { run: 2, text: "Two eggs" };
    expect(foldLive(held, { type: "snapshot", run: 2, text: "Two" })).toBe(held);
    expect(foldLive(held, { type: "snapshot", run: 3, text: "" })).toEqual({ run: 3, text: "" });
  });
});

describe("shownText", () => {
  it("shows the stream only while it is ahead on the same words", () => {
    expect(shownText("Two", "Two eggs")).toBe("Two eggs");
    expect(shownText("Two eggs, toast", "Two eggs")).toBe("Two eggs, toast");
    expect(shownText("Soup", "Two eggs")).toBe("Soup");
  });
});

function feed(...rounds: MealLiveEvent[][]) {
  let call = 0;
  return vi.spyOn(api, "foodMealLive").mockImplementation(async function* () {
    const events = rounds[Math.min(call, rounds.length - 1)] ?? [];
    call += 1;
    for (const e of events) yield e;
  });
}

describe("useMealLive", () => {
  it("retries a feed that is unavailable, and the stored text shows meanwhile", async () => {
    vi.useFakeTimers();
    const spy = feed(
      [{ type: "unavailable" }],
      [
        { type: "snapshot", run: 1, text: "Two" },
        { type: "delta", run: 1, offset: 3, text: " eggs" },
      ],
    );
    const { result } = renderHook(() => useMealLive("m", true, "Tw"));
    await act(async () => {});
    expect(result.current).toBe("Tw");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RETRY_MS);
    });
    expect(spy).toHaveBeenCalledTimes(2);
    expect(result.current).toBe("Two eggs");
  });

  it("stops at the end and shows the stored account once the meal is counted", async () => {
    vi.useFakeTimers();
    const spy = feed([{ type: "snapshot", run: 1, text: "Two eggs" }, { type: "end" }]);
    const { result, rerender } = renderHook(
      ({ estimating, stored }) => useMealLive("m", estimating, stored),
      { initialProps: { estimating: true, stored: "" } },
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RETRY_MS * 2);
    });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(result.current).toBe("Two eggs");
    rerender({ estimating: false, stored: "Two eggs, done" });
    expect(result.current).toBe("Two eggs, done");
  });
});
