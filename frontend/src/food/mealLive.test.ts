import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { EMPTY_LIVE, type LiveText, RETRY_MS, foldLive, shownText, useMealLive } from "./mealLive";
import type { MealLiveEvent } from "./types";

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const fold = (state: LiveText, ...events: MealLiveEvent[]) => events.reduce(foldLive, state);
const delta = (offset: number, text: string, run = 2): MealLiveEvent => ({
  type: "delta",
  run,
  offset,
  text,
});

describe("foldLive", () => {
  const start = foldLive(EMPTY_LIVE, { type: "snapshot", run: 2, text: "Two" });

  it("starts from the snapshot and appends at its offset", () => {
    expect(start).toEqual({ run: 2, text: "Two", ahead: null });
    expect(fold(start, delta(3, " eggs")).text).toBe("Two eggs");
  });

  it("ignores a repeat and another run's slice", () => {
    const held = fold(start, delta(3, " eggs"));
    expect(foldLive(held, delta(0, "Two"))).toBe(held);
    expect(foldLive(held, delta(8, " x", 3))).toBe(held);
  });

  it("keeps a slice past the snapshot aside and joins it once the hole is filled", () => {
    // The stored account said "Two"; the worker is already at offset 8.
    const gapped = fold(start, delta(8, ", rice"), delta(14, " too"));
    expect(gapped.text).toBe("Two");
    expect(gapped.ahead).toEqual({ offset: 8, text: ", rice too" });
    expect(fold(gapped, delta(3, " eggs")).text).toBe("Two eggs, rice too");
    expect(fold(gapped, delta(3, " eggs")).ahead).toBeNull();
  });

  it("joins the held text when a later snapshot reaches it", () => {
    const gapped = fold(start, delta(8, ", rice"));
    const caught = foldLive(gapped, { type: "snapshot", run: 2, text: "Two eggs" });
    expect(caught).toEqual({ run: 2, text: "Two eggs, rice", ahead: null });
  });

  it("starts over on a snapshot of another run and never shortens on its own run", () => {
    const held = fold(start, delta(3, " eggs"));
    expect(foldLive(held, { type: "snapshot", run: 2, text: "Two" })).toBe(held);
    expect(foldLive(held, { type: "snapshot", run: 3, text: "" })).toEqual({
      run: 3,
      text: "",
      ahead: null,
    });
  });
});

describe("an emoji in the account", () => {
  it("lines up, because both ends count UTF-16 units", () => {
    // "🍕 pizza" is 8 units long here, and the box's offset for what follows says 8 too.
    const start = foldLive(EMPTY_LIVE, { type: "snapshot", run: 2, text: "🍕 pizza" });
    expect(fold(start, delta(8, ", two slices")).text).toBe("🍕 pizza, two slices");
    const gapped = foldLive(foldLive(EMPTY_LIVE, { type: "snapshot", run: 2, text: "🍕" }), {
      type: "delta",
      run: 2,
      offset: 8,
      text: ", two",
    });
    expect(fold(gapped, delta(2, " pizza")).text).toBe("🍕 pizza, two");
  });
});

describe("shownText", () => {
  const live = (text: string, run = 2, ahead: LiveText["ahead"] = null): LiveText => ({
    run,
    text,
    ahead,
  });

  it("shows the opening account until the stream's snapshot, then the stream alone", () => {
    expect(shownText("Two", 2, EMPTY_LIVE)).toBe("Two");
    expect(shownText("Two", 2, live("Two eggs"))).toBe("Two eggs");
    // An earlier run's account carried from the day list never outranks the stream.
    expect(shownText("Soup", 2, live("Two eggs"))).toBe("Two eggs");
    expect(shownText("Two eggs, toast", 2, live("Two eggs"))).toBe("Two eggs");
  });

  it("joins a held slice only once the stream itself reaches it", () => {
    expect(shownText("Two eggs", 2, live("Two", 2, { offset: 8, text: ", rice" }))).toBe("Two");
    expect(shownText("", 2, live("Two eggs", 2, { offset: 8, text: ", rice" }))).toBe(
      "Two eggs, rice",
    );
  });

  it("never shows another estimate's words", () => {
    expect(shownText("", 3, live("Two eggs", 2))).toBe("");
    expect(shownText("", 3, EMPTY_LIVE)).toBe("");
    // An older box sends no run: the stream's own is trusted.
    expect(shownText("", null, live("Two eggs"))).toBe("Two eggs");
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
  it("retries a feed that is unavailable, and never falls back to the poll", async () => {
    vi.useFakeTimers();
    const spy = feed(
      [{ type: "unavailable" }],
      [{ type: "snapshot", run: 1, text: "Two" }, delta(3, " eggs", 1)],
    );
    const { result, rerender } = renderHook(({ stored }) => useMealLive("m", true, stored, 1), {
      initialProps: { stored: "Tw" },
    });
    await act(async () => {});
    expect(result.current).toBe("Tw");
    // A poll brings a longer stored account while the feed is down: the chunked path, not shown.
    rerender({ stored: "Two e" });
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
      ({ estimating, stored }) => useMealLive("m", estimating, stored, 1),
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

  it("drops what it held for one meal when the sheet moves to another", async () => {
    feed([{ type: "snapshot", run: 1, text: "Two eggs" }]);
    const { result, rerender } = renderHook(({ id }) => useMealLive(id, true, "", 1), {
      initialProps: { id: "a" },
    });
    await act(async () => {});
    expect(result.current).toBe("Two eggs");
    vi.spyOn(api, "foodMealLive").mockImplementation(async function* () {});
    rerender({ id: "b" });
    expect(result.current).toBe("");
  });

  it("opens the stream again for a new run after the old one ended", async () => {
    const spy = feed(
      [{ type: "snapshot", run: 1, text: "Soup" }, { type: "end" }],
      [{ type: "snapshot", run: 2, text: "Noodles" }],
    );
    const { result, rerender } = renderHook(({ run }) => useMealLive("m", true, "", run), {
      initialProps: { run: 1 },
    });
    await act(async () => {});
    rerender({ run: 2 });
    await act(async () => {});
    expect(spy).toHaveBeenCalledTimes(2);
    expect(result.current).toBe("Noodles");
  });

  it("keeps a stream that already resynced to the run the poll brings", async () => {
    const spy = feed([
      { type: "snapshot", run: 1, text: "Soup" },
      { type: "snapshot", run: 2, text: "Noodles" },
    ]);
    const { result, rerender } = renderHook(({ run }) => useMealLive("m", true, "", run), {
      initialProps: { run: 1 },
    });
    await act(async () => {});
    rerender({ run: 2 });
    await act(async () => {});
    expect(spy).toHaveBeenCalledTimes(1);
    expect(result.current).toBe("Noodles");
  });

  it("shows the stored account, not the old stream, once a retext moves the run on", async () => {
    feed([{ type: "snapshot", run: 1, text: "Two eggs" }]);
    const { result, rerender } = renderHook(({ run }) => useMealLive("m", true, "", run), {
      initialProps: { run: 1 },
    });
    await act(async () => {});
    expect(result.current).toBe("Two eggs");
    rerender({ run: 2 });
    expect(result.current).toBe("");
  });
});
