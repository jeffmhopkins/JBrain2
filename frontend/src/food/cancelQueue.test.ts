import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { flushCancels, queueCancel, queuedCancels } from "./cancelQueue";

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("cancel queue", () => {
  it("also sends a delete queued while a flush is running, and counts the deletes", async () => {
    queueCancel("a");
    const del = vi.spyOn(api, "foodDeleteMealByClient").mockImplementation(async (id) => {
      if (id === "a") queueCancel("b");
    });
    expect(await flushCancels()).toBe(2);
    expect(del.mock.calls.map((c) => c[0])).toEqual(["a", "b"]);
    expect(queuedCancels()).toEqual([]);
  });

  it("drops an entry on a settled 4xx and keeps it on one a later try could pass", async () => {
    for (const id of ["gone", "conflict", "auth", "busy", "down"]) queueCancel(id);
    const status: Record<string, number> = {
      gone: 404,
      conflict: 409,
      auth: 401,
      busy: 429,
      down: 503,
    };
    vi.spyOn(api, "foodDeleteMealByClient").mockImplementation(async (id) => {
      throw new ApiError(status[id] ?? 500, "no");
    });
    expect(await flushCancels()).toBe(0);
    expect(queuedCancels()).toEqual(["auth", "busy", "down"]);
  });

  it("shares one run between overlapping callers", async () => {
    queueCancel("a");
    const del = vi.spyOn(api, "foodDeleteMealByClient").mockResolvedValue();
    const [x, y] = await Promise.all([flushCancels(), flushCancels()]);
    expect([x, y]).toEqual([1, 1]);
    expect(del).toHaveBeenCalledTimes(1);
  });
});
