import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, MUSIC_POLL_MISSES, MUSIC_POLL_MS, api } from "./client";

const track = { id: "t1", prompt: "calm", durationS: 180 };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function job(state: string, extra: Record<string, unknown> = {}) {
  return {
    id: "j1",
    state,
    step: 0,
    total: 8,
    errorStatus: null,
    error: null,
    track: null,
    ...extra,
  };
}

// Steps through the poll sleeps until the render settles.
async function settle<T>(p: Promise<T>): Promise<T> {
  let done = false;
  p.finally(() => {
    done = true;
  }).catch(() => {});
  for (let i = 0; i < 50 && !done; i++) await vi.advanceTimersByTimeAsync(MUSIC_POLL_MS);
  return p;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("api.renderMusic", () => {
  it("starts a job, reports each step, and returns the track once done", async () => {
    vi.useFakeTimers();
    const polls = [job("running", { step: 3 }), job("done", { step: 8, track })];
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/music/jobs") && init?.method === "POST")
        return json(job("running"), 202);
      if (path.endsWith("/api/music/jobs/j1")) return json(polls.shift());
      throw new Error(`unexpected ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const steps: number[] = [];
    const out = await settle(
      api.renderMusic({ prompt: "calm", durationS: 180 }, { onStep: (s) => steps.push(s) }),
    );
    expect(out).toEqual(track);
    expect(steps).toEqual([3, 8]);
  });

  it("throws the failed job's status and words", async () => {
    vi.useFakeTimers();
    const detail = "Not enough free memory to render beside the loaded language model.";
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) =>
        init?.method === "POST"
          ? json(job("running"), 202)
          : json(job("failed", { errorStatus: 503, error: detail })),
      ),
    );
    const err = await settle(api.renderMusic({ prompt: "x", durationS: 60 })).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(503);
    expect((err as ApiError).message).toBe(detail);
  });

  it("rides out a dropped poll, then collects the track", async () => {
    vi.useFakeTimers();
    let n = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) => {
        if (init?.method === "POST") return json(job("running"), 202);
        n += 1;
        if (n === 1) throw new TypeError("network down");
        return json(job("done", { track }));
      }),
    );
    expect(await settle(api.renderMusic({ prompt: "x", durationS: 60 }))).toEqual(track);
  });

  it("gives up after too many failed polls in a row", async () => {
    vi.useFakeTimers();
    let polls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) => {
        if (init?.method === "POST") return json(job("running"), 202);
        polls += 1;
        return json({ detail: "bad gateway" }, 502);
      }),
    );
    const err = await settle(api.renderMusic({ prompt: "x", durationS: 60 })).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(polls).toBe(MUSIC_POLL_MISSES);
  });

  it("a forgotten job (the box restarted) reads as lost, not as music disabled", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) =>
        init?.method === "POST"
          ? json(job("running"), 202)
          : json({ detail: "no such render" }, 404),
      ),
    );
    const err = await settle(api.renderMusic({ prompt: "x", durationS: 60 })).catch((e) => e);
    expect((err as ApiError).status).toBe(502);
    expect((err as ApiError).message).toMatch(/restarted/);
  });

  it("a refused poll (signed out) is final at once", async () => {
    vi.useFakeTimers();
    let polls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) => {
        if (init?.method === "POST") return json(job("running"), 202);
        polls += 1;
        return json({ detail: "not signed in" }, 401);
      }),
    );
    const err = await settle(api.renderMusic({ prompt: "x", durationS: 60 })).catch((e) => e);
    expect((err as ApiError).status).toBe(401);
    expect(polls).toBe(1);
  });

  it("stops waiting when its signal aborts", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => json(job("running"), 202)),
    );
    const ctl = new AbortController();
    const p = api.renderMusic({ prompt: "x", durationS: 60 }, { signal: ctl.signal });
    ctl.abort();
    const err = await settle(p).catch((e) => e);
    expect((err as ApiError).status).toBe(499);
  });
});
