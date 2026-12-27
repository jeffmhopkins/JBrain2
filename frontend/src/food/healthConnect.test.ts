import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { NativeBridge } from "../watchWalk";
import { localDate, shiftDate } from "./format";
import {
  BACKFILLED_KEY,
  BACKFILL_TRIES,
  BACKFILL_TRIES_KEY,
  DAY_CHECK_MS,
  MORE_DISMISSED_KEY,
  MORE_REFUSED_KEY,
  PROMPT_DISMISSED_KEY,
  REFUSED_KEY,
  backfillBurned,
  healthBridge,
  parseDays,
  syncBurned,
  useBurnedSync,
} from "./healthConnect";

type Answer = Record<string, unknown> & { ok: boolean };

function bridge(answers: Record<string, Answer>, caps = ["watch.v1", "health.v1"]) {
  const call = vi.fn(
    async (name: string, _args?: Record<string, unknown>) =>
      answers[name] ?? { ok: false, fix: "UNKNOWN_CALL" },
  );
  const b: NativeBridge = { version: 1, capabilities: () => caps, call };
  window.__jbrainNative = b;
  return call;
}

const DAYS = [
  { date: "2026-12-25", kcal: 2480.4 },
  { date: "2026-12-26", kcal: 900 },
];

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  window.__jbrainNative = undefined;
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("Health Connect bridge", () => {
  it("is found only on a phone app that offers health.v1", () => {
    expect(healthBridge()).toBeNull();
    bridge({}, ["watch.v1"]);
    expect(healthBridge()).toBeNull();
    bridge({});
    expect(healthBridge()).not.toBeNull();
    window.__jbrainNative = {
      version: 1,
      capabilities: () => {
        throw new Error("gone");
      },
      call: vi.fn(),
    };
    expect(healthBridge()).toBeNull();
  });

  it("keeps only well-formed days", () => {
    expect(parseDays("nope")).toEqual([]);
    expect(
      parseDays([
        ...DAYS,
        null,
        { date: "Dec 24", kcal: 100 },
        { date: "2026-12-23", kcal: -5 },
        { date: "2026-12-22", kcal: 25000 },
        { date: "2026-12-21", kcal: "2000" },
      ]),
    ).toEqual(DAYS);
  });

  it("syncs the last 30 days and sends them to the box", async () => {
    const call = bridge({ "health.daily": { ok: true, days: DAYS } });
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(2);
    const b = healthBridge() as NativeBridge;
    expect(await syncBurned(b, "2026-12-26")).toBe(2);
    const window = { from: "2026-11-27", to: "2026-12-26" };
    expect(call).toHaveBeenCalledWith("health.daily", window);
    expect(put).toHaveBeenCalledWith(DAYS, window);
    // A day outside the window asked for is never sent (the box would refuse the whole sync).
    bridge({ "health.daily": { ok: true, days: [...DAYS, { date: "2026-12-27", kcal: 5 }] } });
    await syncBurned(healthBridge() as NativeBridge, "2026-12-26");
    expect(put).toHaveBeenLastCalledWith(DAYS, window);
  });

  it("sends an empty window when the phone holds nothing, and nothing when it can't vouch", async () => {
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    bridge({ "health.daily": { ok: true, days: [] } });
    expect(await syncBurned(healthBridge() as NativeBridge, "2026-12-26")).toBe(0);
    // The box then drops days whose watch records were removed.
    expect(put).toHaveBeenCalledWith([], { from: "2026-11-27", to: "2026-12-26" });
    put.mockClear();
    for (const fix of ["NOT_GRANTED", "UNVERIFIED"]) {
      bridge({ "health.daily": { ok: false, fix } });
      expect(await syncBurned(healthBridge() as NativeBridge, "2026-12-26")).toBeNull();
    }
    expect(put).not.toHaveBeenCalled();
  });
});

describe("useBurnedSync", () => {
  it("shows nothing and calls nothing in a plain browser", async () => {
    const put = vi.spyOn(api, "foodPutBurned");
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await act(async () => {});
    expect(result.current.state).toBe("none");
    expect(put).not.toHaveBeenCalled();
  });

  it("shows nothing when Health Connect is missing", async () => {
    bridge({ "health.status": { ok: true, available: "not_installed", granted: false } });
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await act(async () => {});
    expect(result.current.state).toBe("none");
  });

  it("syncs on opening when granted, and tells the screen", async () => {
    const call = bridge({
      "health.status": { ok: true, available: "ready", granted: true },
      "health.daily": { ok: true, days: DAYS },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(2);
    const synced = vi.fn();
    const { result } = renderHook(() => useBurnedSync(synced));
    await waitFor(() => expect(synced).toHaveBeenCalledTimes(1));
    expect(result.current.state).toBe("on");
    expect(call).toHaveBeenCalledWith("health.daily", expect.any(Object));
  });

  it("syncs again when the screen comes back and when the day turns over", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2026, 11, 26, 23, 59, 30));
    const call = bridge({
      "health.status": { ok: true, available: "ready", granted: true },
      "health.daily": { ok: true, days: [] },
    });
    renderHook(() => useBurnedSync(() => {}));
    const daily = () => call.mock.calls.filter(([n]) => n === "health.daily");
    await waitFor(() => expect(daily()).toHaveLength(1));
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(daily()).toHaveLength(2));
    await act(async () => {
      vi.advanceTimersByTime(DAY_CHECK_MS);
    });
    await waitFor(() => expect(daily()).toHaveLength(3));
    expect(daily().at(-1)?.[1]).toEqual({ from: "2026-11-28", to: "2026-12-27" });
  });

  it("asks once: Connect grants and syncs, Not now puts the prompt away for good", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: false },
      "health.request": { ok: true, granted: true },
      "health.daily": { ok: true, days: DAYS },
    });
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(2);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.state).toBe("ask"));
    await act(async () => {
      await result.current.connect();
    });
    expect(result.current.state).toBe("on");
    expect(put).toHaveBeenCalledWith(
      expect.any(Array),
      expect.objectContaining({ to: expect.any(String) }),
    );

    const again = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(again.result.current.state).toBe("ask"));
    act(() => again.result.current.dismiss());
    expect(again.result.current.state).toBe("off");
    expect(localStorage.getItem(PROMPT_DISMISSED_KEY)).toBe("1");
    const later = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(later.result.current.state).toBe("off"));
  });

  it("asks for more health data on Today when only calories is allowed, and syncs regardless", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: true, scope: "partial" },
      "health.request": { ok: true, granted: true, scope: "all" },
      "health.daily": { ok: true, days: [] },
    });
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.more).toBe("ask"));
    expect(result.current.state).toBe("on");
    await waitFor(() => expect(put).toHaveBeenCalled());
    await act(async () => {
      await result.current.allowMore();
    });
    expect(result.current.more).toBe("none");
  });

  it("puts Allow more away after Not now, or after Android's second no, keeping it for Trends", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: true, scope: "partial" },
      "health.request": { ok: true, granted: true, scope: "partial" },
      "health.daily": { ok: true, days: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const first = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(first.result.current.more).toBe("ask"));
    await act(async () => {
      await first.result.current.allowMore();
    });
    expect(first.result.current.more).toBe("off");
    expect(first.result.current.moreRefused).toBe(true);
    expect(first.result.current.state).toBe("on");
    expect(localStorage.getItem(MORE_DISMISSED_KEY)).toBeNull();
    const second = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(second.result.current.more).toBe("ask"));
    await act(async () => {
      await second.result.current.allowMore();
    });
    expect(localStorage.getItem(MORE_REFUSED_KEY)).toBe("2");
    expect(localStorage.getItem(MORE_DISMISSED_KEY)).toBe("1");
    const third = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(third.result.current.more).toBe("off"));
    localStorage.clear();
    const fourth = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(fourth.result.current.more).toBe("ask"));
    act(() => fourth.result.current.dismissMore());
    expect(fourth.result.current.more).toBe("off");
    expect(localStorage.getItem(MORE_DISMISSED_KEY)).toBe("1");
  });

  it("offers nothing more once every type is allowed", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: true, scope: "all" },
      "health.daily": { ok: true, days: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.state).toBe("on"));
    expect(result.current.more).toBe("none");
  });

  it("reads the year once history is allowed: recent days windowed, older ones add-only", async () => {
    const call = bridge({
      "health.status": { ok: true, available: "ready", granted: true, scope: "all", history: true },
      "health.daily": { ok: true, days: [] },
    });
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const synced = vi.fn();
    renderHook(() => useBurnedSync(synced));
    await waitFor(() => expect(localStorage.getItem(BACKFILLED_KEY)).not.toBeNull());
    const today = localDate();
    const reads = call.mock.calls
      .filter(([n]) => n === "health.daily")
      .map(([, w]) => w as { from: string; to: string });
    // The recent 30 first, the only window the box may prune; then back through the year.
    expect(put.mock.calls[0]?.[1]).toEqual({ from: shiftDate(today, -29), to: today });
    expect(reads[0]).toEqual({ from: shiftDate(today, -29), to: today });
    expect(put.mock.calls.slice(1).every(([, w]) => w === undefined)).toBe(true);
    expect(reads.at(-1)?.from).toBe(shiftDate(today, -364));
    for (let i = 1; i < reads.length; i++) {
      expect(reads[i]?.to).toBe(shiftDate(reads[i - 1]?.from ?? "", -1));
    }
    expect(synced).toHaveBeenCalled();

    put.mockClear();
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0]?.[1]).toEqual({ from: shiftDate(today, -29), to: today });
  });

  it("keeps the recent days fresh when an older chunk fails, and tries the year again next visit", async () => {
    let calls = 0;
    const call = vi.fn(async (name: string) => {
      if (name === "health.status")
        return { ok: true, available: "ready", granted: true, scope: "all", history: true };
      calls += 1;
      return calls === 3 ? { ok: false, fix: "UNVERIFIED" } : { ok: true, days: [] };
    });
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const synced = vi.fn();
    const first = renderHook(() => useBurnedSync(synced));
    await waitFor(() => expect(calls).toBe(3));
    await act(async () => {});
    // The recent window and the first older chunk went; the failed one sent nothing.
    expect(put).toHaveBeenCalledTimes(2);
    expect(put.mock.calls[0]?.[1]).toEqual({ from: shiftDate(localDate(), -29), to: localDate() });
    expect(synced).toHaveBeenCalled();
    expect(localStorage.getItem(BACKFILLED_KEY)).toBeNull();
    expect(localStorage.getItem(BACKFILL_TRIES_KEY)).toBe("1");
    first.unmount();
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(localStorage.getItem(BACKFILLED_KEY)).toBe(localDate()));
    expect(localStorage.getItem(BACKFILL_TRIES_KEY)).toBeNull();

    localStorage.clear();
    put.mockClear();
    bridge({
      "health.status": {
        ok: true,
        available: "ready",
        granted: true,
        scope: "partial",
        history: false,
      },
      "health.daily": { ok: true, days: [] },
    });
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(localStorage.getItem(BACKFILLED_KEY)).toBeNull();
  });

  it("leaves the year as far as it got after its tries", async () => {
    const call = vi.fn(async (name: string, args?: Record<string, unknown>) => {
      if (name === "health.status")
        return { ok: true, available: "ready", granted: true, scope: "all", history: true };
      // The recent window reads; every older chunk fails.
      return args?.to === localDate() ? { ok: true, days: [] } : { ok: false, fix: "UNVERIFIED" };
    });
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    for (let visit = 1; visit <= BACKFILL_TRIES; visit++) {
      const hook = renderHook(() => useBurnedSync(() => {}));
      await waitFor(() =>
        expect(
          visit < BACKFILL_TRIES
            ? localStorage.getItem(BACKFILL_TRIES_KEY)
            : localStorage.getItem(BACKFILLED_KEY),
        ).toBe(visit < BACKFILL_TRIES ? String(visit) : localDate()),
      );
      hook.unmount();
    }
    call.mockClear();
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() =>
      expect(call.mock.calls.filter(([n]) => n === "health.daily")).toHaveLength(1),
    );
    await act(async () => {});
    expect(call.mock.calls.filter(([n]) => n === "health.daily")).toHaveLength(1);
  });

  it("chunks the year before the recent 30 days, newest first, with no window", async () => {
    const call = bridge({
      "health.daily": {
        ok: true,
        days: [
          { date: "2026-11-27", kcal: 900 },
          { date: "2026-11-28", kcal: 800 },
        ],
      },
    });
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(1);
    expect(await backfillBurned(healthBridge() as NativeBridge, "2026-12-27")).toBe(6);
    expect(call.mock.calls.map(([, w]) => w)).toEqual([
      { from: "2026-09-29", to: "2026-11-27" },
      { from: "2026-07-31", to: "2026-09-28" },
      { from: "2026-06-01", to: "2026-07-30" },
      { from: "2026-04-02", to: "2026-05-31" },
      { from: "2026-02-01", to: "2026-04-01" },
      { from: "2025-12-28", to: "2026-01-31" },
    ]);
    expect(put.mock.calls.every(([, w]) => w === undefined)).toBe(true);
    // A day outside a chunk's read never rides along in it: the 28th belongs to the recent sync.
    expect(put.mock.calls[0]?.[0]).toEqual([{ date: "2026-11-27", kcal: 900 }]);
    expect(put.mock.calls.at(-1)?.[0]).toEqual([]);
  });

  it("counts a connect that left other types off as the first ask for the rest", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: false, scope: "none" },
      "health.request": { ok: true, granted: true, scope: "partial" },
      "health.daily": { ok: true, days: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.state).toBe("ask"));
    await act(async () => {
      await result.current.connect();
    });
    expect(result.current.more).toBe("off");
    expect(localStorage.getItem(MORE_REFUSED_KEY)).toBe("1");
  });

  it("goes back to Connect when calories was turned off on the Allow more screen", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: true, scope: "partial" },
      "health.request": { ok: true, granted: false, scope: "none" },
      "health.daily": { ok: true, days: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.more).toBe("ask"));
    await act(async () => {
      await result.current.allowMore();
    });
    expect(result.current.state).toBe("off");
    expect(result.current.more).toBe("none");
  });

  it("counts no refusal when the bridge fails on Allow more", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: true, scope: "partial" },
      "health.request": { ok: false, fix: "BUSY" },
      "health.daily": { ok: true, days: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.more).toBe("ask"));
    await act(async () => {
      await result.current.allowMore();
    });
    expect(localStorage.getItem(MORE_REFUSED_KEY)).toBeNull();
    expect(result.current.more).toBe("ask");
    expect(result.current.moreRefused).toBe(false);
    expect(result.current.state).toBe("on");
  });

  it("forgets an earlier refusal once the owner grants it", async () => {
    localStorage.setItem(REFUSED_KEY, "1");
    bridge({
      "health.status": { ok: true, available: "ready", granted: false },
      "health.request": { ok: true, granted: true },
      "health.daily": { ok: true, days: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(result.current.state).toBe("ask"));
    await act(async () => {
      await result.current.connect();
    });
    expect(localStorage.getItem(REFUSED_KEY)).toBeNull();
  });

  it("offers Today's prompt once more after one no, and puts it away after the second", async () => {
    bridge({
      "health.status": { ok: true, available: "ready", granted: false },
      "health.request": { ok: true, granted: false },
    });
    const first = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(first.result.current.state).toBe("ask"));
    await act(async () => {
      await first.result.current.connect();
    });
    expect(first.result.current.state).toBe("off");
    expect(first.result.current.refused).toBe(true);
    expect(localStorage.getItem(PROMPT_DISMISSED_KEY)).toBeNull();
    const second = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(second.result.current.state).toBe("ask"));
    await act(async () => {
      await second.result.current.connect();
    });
    expect(localStorage.getItem(REFUSED_KEY)).toBe("2");
    expect(localStorage.getItem(PROMPT_DISMISSED_KEY)).toBe("1");
    const later = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(later.result.current.state).toBe("off"));
  });
});
