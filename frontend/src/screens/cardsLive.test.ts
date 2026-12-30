import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type CardLiveEvent, api } from "../api/client";
import { EMPTY_SCAN, RETRY_MS, type ScanLive, foldScan, shownStep, useScanLive } from "./cardsLive";

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const d = (step: number, offset: number, text: string, run = 1): CardLiveEvent => ({
  type: "delta",
  step,
  run,
  offset,
  text,
});
const fold = (...events: CardLiveEvent[]) => events.reduce<ScanLive>(foldScan, EMPTY_SCAN);

describe("foldScan", () => {
  it("builds each step's thinking from its own slices", () => {
    const s = fold(d(0, 0, "Holo "), d(1, 0, "Next"), d(0, 5, "rare"));
    expect(shownStep(s.steps.get(0))).toBe("Holo rare");
    expect(shownStep(s.steps.get(1))).toBe("Next");
  });

  it("ignores a repeat, adds only the new end of an overlap, and marks a replayed tail", () => {
    const s = fold(d(0, 3, "lo "), d(0, 3, "lo "), d(0, 4, "o rare"));
    expect(shownStep(s.steps.get(0))).toBe("…lo rare");
  });

  it("starts over on a new scan and drops a straggler from the last one", () => {
    const s = fold(d(0, 0, "old"), d(0, 0, "new", 2), d(0, 3, " late", 1));
    expect(s.run).toBe(2);
    expect(shownStep(s.steps.get(0))).toBe("new");
  });
});

describe("useScanLive", () => {
  it("retries a feed that is unavailable and stops at the end", async () => {
    vi.useFakeTimers();
    let call = 0;
    const spy = vi.spyOn(api, "cardStackLive").mockImplementation(async function* () {
      call += 1;
      if (call === 1) yield { type: "unavailable" } as CardLiveEvent;
      else {
        yield d(0, 0, "Holo");
        yield { type: "end" } as CardLiveEvent;
      }
    });
    const { result } = renderHook(() => useScanLive("s", true));
    await act(async () => {});
    expect(result.current.steps.size).toBe(0);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RETRY_MS * 3);
    });
    expect(spy).toHaveBeenCalledTimes(2);
    expect(shownStep(result.current.steps.get(0))).toBe("Holo");
  });

  it("opens nothing while the stack is not scanning", () => {
    const spy = vi.spyOn(api, "cardStackLive");
    renderHook(() => useScanLive("s", false));
    expect(spy).not.toHaveBeenCalled();
  });
});
