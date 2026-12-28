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
  MAX_STAGES,
  MINUTES_FILLED_KEY,
  MINUTES_SYNCED_KEY,
  MORE_DISMISSED_KEY,
  MORE_REFUSED_KEY,
  PROMPT_DISMISSED_KEY,
  REFUSED_KEY,
  RESYNC_MS,
  backfillBurned,
  backfillTriesKey,
  backfilledKey,
  fillGap,
  fillMinutes,
  healthBridge,
  heldTypes,
  parseDays,
  parseHeart,
  parseSessions,
  syncBurned,
  syncType,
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

/** A phone that answers every read with one day: the last one asked for. */
function echo(status: Answer) {
  const call = vi.fn(async (name: string, args?: Record<string, unknown>) =>
    name === "health.status" ? status : { ok: true, days: [{ date: String(args?.to), kcal: 1 }] },
  );
  window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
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
    // The box may prune only back to the oldest day the phone answered with.
    const answered = { from: "2026-12-25", to: "2026-12-26" };
    expect(put).toHaveBeenCalledWith(DAYS, answered);
    // A day outside the window asked for is never sent (the box would refuse the whole sync).
    bridge({ "health.daily": { ok: true, days: [...DAYS, { date: "2026-12-27", kcal: 5 }] } });
    await syncBurned(healthBridge() as NativeBridge, "2026-12-26");
    expect(put).toHaveBeenLastCalledWith(DAYS, answered);
  });

  it("sends nothing when the phone holds nothing, or when it can't vouch", async () => {
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    // A revoked permission, a new phone or a wiped Health Connect reads empty: the box keeps
    // every day it has.
    bridge({ "health.daily": { ok: true, days: [] } });
    expect(await syncBurned(healthBridge() as NativeBridge, "2026-12-26")).toBe(0);
    expect(put).not.toHaveBeenCalled();
    for (const fix of ["NOT_GRANTED", "UNVERIFIED"]) {
      bridge({ "health.daily": { ok: false, fix } });
      expect(await syncBurned(healthBridge() as NativeBridge, "2026-12-26")).toBeNull();
    }
    expect(put).not.toHaveBeenCalled();
  });

  it("prunes a short read only back to its own oldest day, for every type", async () => {
    bridge({
      "health.daily": { ok: true, days: [{ date: "2026-12-20", kcal: 2000 }] },
      "health.sleep": { ok: true, sessions: [{ ...NIGHT, night: "2026-12-24" }] },
      "health.heart": { ok: true, days: [{ date: "2026-12-22", resting: 60 }] },
    });
    const burned = vi.spyOn(api, "foodPutBurned").mockResolvedValue(1);
    const sleep = vi.spyOn(api, "foodPutSleep").mockResolvedValue(1);
    const heart = vi.spyOn(api, "foodPutHeart").mockResolvedValue(1);
    const b = healthBridge() as NativeBridge;
    for (const type of ["burned", "sleep", "heart"] as const) await syncType(b, type, "2026-12-26");
    expect(burned.mock.calls[0]?.[1]).toEqual({ from: "2026-12-20", to: "2026-12-26" });
    expect(sleep.mock.calls[0]?.[1]).toEqual({ from: "2026-12-24", to: "2026-12-26" });
    expect(heart.mock.calls[0]?.[1]).toEqual({ from: "2026-12-22", to: "2026-12-26" });
    bridge({
      "health.daily": { ok: true, days: [] },
      "health.sleep": { ok: true, sessions: [] },
      "health.heart": { ok: true, days: [] },
    });
    for (const type of ["burned", "sleep", "heart"] as const) {
      expect(await syncType(healthBridge() as NativeBridge, type, "2026-12-26")).toBe(0);
    }
    expect(burned).toHaveBeenCalledTimes(1);
    expect(sleep).toHaveBeenCalledTimes(1);
    expect(heart).toHaveBeenCalledTimes(1);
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
      "health.daily": { ok: true, days: DAYS },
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
    const call = echo({ ok: true, available: "ready", granted: true, scope: "all", history: true });
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const synced = vi.fn();
    renderHook(() => useBurnedSync(synced));
    await waitFor(() => expect(localStorage.getItem(BACKFILLED_KEY)).not.toBeNull());
    const today = localDate();
    const reads = call.mock.calls
      .filter(([n]) => n === "health.daily")
      .map(([, w]) => w as { from: string; to: string });
    // The recent 30 first, the only window the box may prune; then back through the year.
    expect(put.mock.calls[0]?.[1]).toEqual({ from: today, to: today });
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
    expect(put.mock.calls[0]?.[1]).toEqual({ from: today, to: today });
  });

  it("keeps the recent days fresh when an older chunk fails, and tries the year again next visit", async () => {
    let calls = 0;
    const call = vi.fn(async (name: string, args?: Record<string, unknown>) => {
      if (name === "health.status")
        return { ok: true, available: "ready", granted: true, scope: "all", history: true };
      calls += 1;
      return calls === 3
        ? { ok: false, fix: "UNVERIFIED" }
        : { ok: true, days: [{ date: String(args?.to), kcal: 1 }] };
    });
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const synced = vi.fn();
    const first = renderHook(() => useBurnedSync(synced));
    await waitFor(() => expect(calls).toBe(3));
    await act(async () => {});
    // The recent window and the first older chunk went; the failed one sent nothing.
    expect(put).toHaveBeenCalledTimes(2);
    expect(put.mock.calls[0]?.[1]).toEqual({ from: localDate(), to: localDate() });
    expect(synced).toHaveBeenCalled();
    expect(localStorage.getItem(BACKFILLED_KEY)).toBeNull();
    expect(localStorage.getItem(BACKFILL_TRIES_KEY)).toBe("1");
    first.unmount();
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(localStorage.getItem(BACKFILLED_KEY)).toBe(localDate()));
    expect(localStorage.getItem(BACKFILL_TRIES_KEY)).toBeNull();

    localStorage.clear();
    put.mockClear();
    echo({ ok: true, available: "ready", granted: true, scope: "partial", history: false });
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
    // Only the chunk holding a day is sent: an empty chunk says nothing the box should keep.
    expect(await backfillBurned(healthBridge() as NativeBridge, "2026-12-27")).toBe(1);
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
    expect(put).toHaveBeenCalledTimes(1);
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

const NIGHT = {
  id: "hc-1",
  night: "2026-12-26",
  start: "2026-12-25T23:00:00Z",
  end: "2026-12-26T07:00:00Z",
  stages: [{ start: "2026-12-25T23:00:00Z", end: "2026-12-26T01:00:00Z", stage: "deep" }],
  source: "com.watch.app",
};

describe("sleep and heart rate (F5)", () => {
  it("keeps only the sessions and figures the box would take", () => {
    expect(parseSessions("nope")).toEqual([]);
    const stage = NIGHT.stages[0];
    expect(
      parseSessions([
        NIGHT,
        { ...NIGHT, id: "" },
        { ...NIGHT, id: "x".repeat(201) },
        { ...NIGHT, night: "Dec 26" },
        { ...NIGHT, end: NIGHT.start },
        { ...NIGHT, start: "2026-12-24T06:00:00Z" },
        null,
      ]),
    ).toEqual([NIGHT]);
    const [odd] = parseSessions([
      { ...NIGHT, source: "", stages: [stage, { ...stage, stage: "dreaming" }, "x"] },
    ]);
    expect(odd?.stages).toEqual([stage]);
    expect(odd && "source" in odd).toBe(false);
    const [many] = parseSessions([{ ...NIGHT, stages: Array(400).fill(stage) }]);
    expect(many?.stages).toHaveLength(MAX_STAGES);

    expect(
      parseHeart([
        { date: "2026-12-26", resting: 57.5, min: 10, avg: 70, max: 300 },
        { date: "2026-12-25", resting: Number.NaN },
        { date: "soon", resting: 60 },
      ]),
    ).toEqual([{ date: "2026-12-26", resting: 57.5, avg: 70 }]);
    // Slices keep only a whole second and a beating rate, and alone still make a day.
    expect(
      parseHeart([
        { date: "2026-12-26", min: 48, samples: [[1, 55.4], [2.5, 60], [3, 300], "x", [4]] },
        { date: "2026-12-25", samples: [[1, 61]] },
        { date: "2026-12-24", samples: [] },
      ]),
    ).toEqual([
      { date: "2026-12-26", min: 48, samples: [[1, 55]] },
      { date: "2026-12-25", samples: [[1, 61]] },
    ]);
  });

  it("reads which types are held, an older app's calories by its grant alone", () => {
    expect(heldTypes({ granted: true })).toEqual(["burned"]);
    expect(heldTypes({ granted: false })).toEqual([]);
    expect(
      heldTypes({ granted: true, types: { burned: true, sleep: false, heart: true } }),
    ).toEqual(["burned", "heart"]);
  });

  it("syncs each type's last 30 days with its window", async () => {
    const call = bridge({
      "health.sleep": {
        ok: true,
        sessions: [NIGHT, { ...NIGHT, id: "late", night: "2026-12-27" }],
      },
      "health.heart": { ok: true, days: [{ date: "2026-12-26", resting: 58 }] },
    });
    const sleep = vi.spyOn(api, "foodPutSleep").mockResolvedValue(1);
    const heart = vi.spyOn(api, "foodPutHeart").mockResolvedValue(1);
    const b = healthBridge() as NativeBridge;
    const window = { from: "2026-11-27", to: "2026-12-26" };
    expect(await syncType(b, "sleep", "2026-12-26")).toBe(1);
    expect(call).toHaveBeenCalledWith("health.sleep", window);
    // A night outside the window is never sent: the box would refuse the whole sync.
    expect(sleep).toHaveBeenCalledWith([NIGHT], { from: "2026-12-26", to: "2026-12-26" });
    expect(await syncType(b, "heart", "2026-12-26")).toBe(1);
    expect(heart).toHaveBeenCalledWith([{ date: "2026-12-26", resting: 58 }], {
      from: "2026-12-26",
      to: "2026-12-26",
    });
  });

  it("syncs only the types held, and backfills each type's year under its own key", async () => {
    const call = bridge({
      "health.status": {
        ok: true,
        available: "ready",
        granted: true,
        scope: "partial",
        history: true,
        types: { burned: true, sleep: true, heart: false },
      },
      "health.daily": { ok: true, days: [] },
      "health.sleep": { ok: true, sessions: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    const sleep = vi.spyOn(api, "foodPutSleep").mockResolvedValue(0);
    const heart = vi.spyOn(api, "foodPutHeart");
    // Burned's year was read before F5: sleep still gets its own.
    localStorage.setItem(backfilledKey("burned"), "2026-12-01");
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(localStorage.getItem(backfilledKey("sleep"))).not.toBeNull());
    const today = localDate();
    const daily = call.mock.calls.filter(([n]) => n === "health.daily");
    expect(daily).toHaveLength(1);
    const sleeps = call.mock.calls.filter(([n]) => n === "health.sleep");
    expect(sleeps[0]?.[1]).toEqual({ from: shiftDate(today, -29), to: today });
    expect(sleeps.at(-1)?.[1]).toMatchObject({ from: shiftDate(today, -364) });
    expect(sleep.mock.calls.slice(1).every(([, w]) => w === undefined)).toBe(true);
    // Heart was turned off: never synced, so the box's copy is never cleared by an empty sync.
    expect(call.mock.calls.some(([n]) => n === "health.heart")).toBe(false);
    expect(heart).not.toHaveBeenCalled();
    expect(localStorage.getItem(backfilledKey("heart"))).toBeNull();
    expect(localStorage.getItem(backfillTriesKey("sleep"))).toBeNull();
  });

  it("fills the heart lines' minutes once, a week at a time, add-only, going on where it stopped", async () => {
    const days = (to: string) => [{ date: to, resting: 60, samples: [[1, 60]] }];
    let fail = "";
    const call = vi.fn(async (_n: string, args?: Record<string, unknown>) =>
      args?.to === fail
        ? { ok: false, fix: "UNREADABLE" }
        : { ok: true, days: days(String(args?.to)) },
    );
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    const put = vi.spyOn(api, "foodPutHeart").mockResolvedValue(1);
    const today = "2026-12-28";
    // The third week fails: the two before it are kept, and the next fill starts after them.
    fail = shiftDate(today, -3 - 14);
    expect(await fillMinutes(healthBridge() as NativeBridge, today, false)).toBe(false);
    expect(call.mock.calls.map(([, a]) => a)).toEqual([
      { from: shiftDate(today, -9), to: shiftDate(today, -3), minutes: "all" },
      { from: shiftDate(today, -16), to: shiftDate(today, -10), minutes: "all" },
      { from: shiftDate(today, -23), to: shiftDate(today, -17), minutes: "all" },
    ]);
    expect(put.mock.calls.every(([, w]) => w === undefined)).toBe(true);
    expect(localStorage.getItem(MINUTES_FILLED_KEY)).toBe(shiftDate(today, -16));
    fail = "";
    call.mockClear();
    expect(await fillMinutes(healthBridge() as NativeBridge, today, false)).toBe(true);
    // From the third week to the 30 days' first: two calls, the last one short.
    expect(call.mock.calls.map(([, a]) => a)).toEqual([
      { from: shiftDate(today, -23), to: shiftDate(today, -17), minutes: "all" },
      { from: shiftDate(today, -29), to: shiftDate(today, -24), minutes: "all" },
    ]);
    call.mockClear();
    expect(await fillMinutes(healthBridge() as NativeBridge, today, false)).toBe(true);
    expect(call).not.toHaveBeenCalled();
    // History allowed later: the year goes on from where the 30 days ended, 8 weeks a visit.
    expect(await fillMinutes(healthBridge() as NativeBridge, today, true)).toBe(false);
    expect(call).toHaveBeenCalledTimes(8);
    expect(call.mock.calls[0]?.[1]).toMatchObject({ to: shiftDate(today, -30) });
    expect(localStorage.getItem(MINUTES_FILLED_KEY)).toBe(shiftDate(today, -85));
    call.mockClear();
    while (!(await fillMinutes(healthBridge() as NativeBridge, today, true))) {}
    expect(call.mock.calls.at(-1)?.[1]).toMatchObject({ from: shiftDate(today, -364) });
  });

  it("fills the days the recent window passed by while the page was shut, within the 30 days", async () => {
    const call = vi.fn(async (_n: string, args?: Record<string, unknown>) => ({
      ok: true,
      days: [{ date: String(args?.to), resting: 60 }],
    }));
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    vi.spyOn(api, "foodPutHeart").mockResolvedValue(1);
    const b = healthBridge() as NativeBridge;
    const today = "2026-12-28";
    // Synced today or yesterday: nothing, or the one day that just left the window.
    expect(await fillGap(b, today, today)).toBe(true);
    expect(call).not.toHaveBeenCalled();
    expect(await fillGap(b, today, "2026-12-27")).toBe(true);
    expect(call.mock.calls.map(([, a]) => a)).toEqual([
      { from: "2026-12-25", to: "2026-12-25", minutes: "all" },
    ]);
    call.mockClear();
    // Ten days away: the eight days between, newest first.
    expect(await fillGap(b, today, "2026-12-18")).toBe(true);
    expect(call.mock.calls.map(([, a]) => a)).toEqual([
      { from: "2026-12-19", to: "2026-12-25", minutes: "all" },
      { from: "2026-12-16", to: "2026-12-18", minutes: "all" },
    ]);
    call.mockClear();
    // Months away: only as far back as the routine sync's 30 days; never synced: nothing.
    await fillGap(b, today, "2026-08-01");
    expect(call.mock.calls.at(-1)?.[1]).toMatchObject({ from: "2026-11-29" });
    call.mockClear();
    expect(await fillGap(b, today, null)).toBe(true);
    expect(call).not.toHaveBeenCalled();
  });

  it("fills the minutes only from a phone app that reads them", async () => {
    const status = {
      ok: true,
      available: "ready",
      granted: true,
      scope: "all",
      history: false,
      types: { burned: true, sleep: true, heart: true },
    };
    for (const minutes of [false, true]) {
      localStorage.clear();
      const call = bridge({
        "health.status": { ...status, minutes },
        "health.daily": { ok: true, days: [] },
        "health.sleep": { ok: true, sessions: [] },
        "health.heart": { ok: true, days: [] },
      });
      const { unmount } = renderHook(() => useBurnedSync(() => {}));
      // The routine heart sync stamps the day only for an app that reads minutes, so the old
      // app's case waits on the whole sync instead: its last call is the one-time fill's place.
      await waitFor(() => expect(call.mock.calls.some(([n]) => n === "health.heart")).toBe(true));
      if (minutes) {
        await waitFor(() => expect(localStorage.getItem(MINUTES_SYNCED_KEY)).not.toBeNull());
        await waitFor(() => expect(localStorage.getItem(MINUTES_FILLED_KEY)).not.toBeNull());
      } else {
        await new Promise((r) => setTimeout(r, 50));
        expect(localStorage.getItem(MINUTES_SYNCED_KEY)).toBeNull();
      }
      const all = call.mock.calls.filter(([, a]) => a?.minutes === "all");
      expect(all.length > 0).toBe(minutes);
      unmount();
    }
  });

  it("syncs the types still held when calories was turned off", async () => {
    const call = bridge({
      "health.status": {
        ok: true,
        available: "ready",
        granted: false,
        types: { burned: false, sleep: true, heart: false },
      },
      "health.sleep": { ok: true, sessions: [{ ...NIGHT, night: localDate() }] },
    });
    const sleep = vi.spyOn(api, "foodPutSleep").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(sleep).toHaveBeenCalledTimes(1));
    expect(result.current.state).toBe("ask");
    expect(call.mock.calls.some(([n]) => n === "health.daily")).toBe(false);
  });

  it("runs one sync at a time, and counts a failed year once a visit", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    let inFlight = 0;
    let most = 0;
    const call = vi.fn(async (name: string, args?: Record<string, unknown>) => {
      if (name === "health.status")
        return {
          ok: true,
          available: "ready",
          granted: true,
          history: true,
          types: { burned: true, sleep: false, heart: false },
        };
      inFlight += 1;
      most = Math.max(most, inFlight);
      await gate;
      inFlight -= 1;
      // The recent window reads; every older chunk fails.
      return (args?.to as string) === localDate() ? { ok: true, days: [] } : { ok: false };
    });
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    renderHook(() => useBurnedSync(() => {}));
    await waitFor(() => expect(inFlight).toBe(1));
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    release();
    await waitFor(() => expect(localStorage.getItem(backfillTriesKey("burned"))).toBe("1"));
    // The queued pass ran after the first, never beside it, and did not try the year again.
    await waitFor(() =>
      expect(call.mock.calls.filter(([n]) => n === "health.daily").length).toBeGreaterThan(2),
    );
    expect(most).toBe(1);
    expect(localStorage.getItem(backfillTriesKey("burned"))).toBe("1");
  });

  it("syncs again every RESYNC_MS while the page is open, for a night the watch sends late", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2026, 11, 27, 7, 23));
    const call = bridge({
      "health.status": {
        ok: true,
        available: "ready",
        granted: true,
        types: { burned: true, sleep: true, heart: false },
      },
      "health.daily": { ok: true, days: [] },
      "health.sleep": { ok: true, sessions: [] },
    });
    vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
    vi.spyOn(api, "foodPutSleep").mockResolvedValue(0);
    const { result } = renderHook(() => useBurnedSync(() => {}));
    const sleeps = () => call.mock.calls.filter(([n]) => n === "health.sleep");
    await waitFor(() => expect(sleeps()).toHaveLength(1));
    expect(result.current.held).toEqual(["burned", "sleep"]);
    expect(sleeps()[0]?.[1]).toEqual({ from: "2026-11-28", to: "2026-12-27" });
    await act(async () => {
      vi.advanceTimersByTime(RESYNC_MS);
    });
    await waitFor(() => expect(sleeps()).toHaveLength(2));
    await act(async () => {
      result.current.checkAgain();
    });
    await waitFor(() => expect(sleeps()).toHaveLength(3));
  });
});
