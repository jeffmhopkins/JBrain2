// The axis and the day lanes step by the calendar, so a night with a clock change still lands
// on 6 AM and on each midnight. Run in America/New_York: 2026-03-08 springs forward (a 23-hour
// day) and 2026-11-01 falls back (a 25-hour day).

import { afterAll, beforeAll, describe, expect, it } from "vitest";

// The app's types carry no Node globals; the test runner is Node all the same.
const env = (globalThis as unknown as { process: { env: Record<string, string | undefined> } })
  .process.env;
const zone = env.TZ;
let lan: typeof import("./lanTime");

beforeAll(async () => {
  env.TZ = "America/New_York";
  lan = await import("./lanTime");
});

afterAll(() => {
  if (zone === undefined) Reflect.deleteProperty(env, "TZ");
  else env.TZ = zone;
});

const hours = (ts: number[]) => ts.map((t) => new Date(t).getHours());

describe("lanTime across a clock change", () => {
  it("is really running in New York", () => {
    // 2026-03-08 12:00 UTC is 8 AM EDT, after the spring-forward.
    expect(new Date(Date.UTC(2026, 2, 8, 12)).getHours()).toBe(8);
  });

  it("springs forward: a 23-hour day still ticks at 6 AM, noon, 6 PM", () => {
    const start = new Date(2026, 2, 8).getTime();
    const end = new Date(2026, 2, 9).getTime();
    expect(end - start).toBe(23 * 3_600_000);
    expect(hours(lan.ticks(start, end))).toEqual([6, 12, 18]);
    expect(lan.daysBefore(new Date(2026, 2, 9, 9).getTime(), 1)).toBe(start);
    expect(lan.daysBefore(new Date(2026, 2, 8, 9).getTime(), -1)).toBe(end);
    expect(lan.midnights(start - 3_600_000, end + 3_600_000)).toEqual([start, end]);
  });

  it("falls back: a 25-hour day still ticks at 6 AM, noon, 6 PM", () => {
    const start = new Date(2026, 10, 1).getTime();
    const end = new Date(2026, 10, 2).getTime();
    expect(end - start).toBe(25 * 3_600_000);
    expect(hours(lan.ticks(start, end))).toEqual([6, 12, 18]);
    expect(lan.daysBefore(new Date(2026, 10, 2, 9).getTime(), 1)).toBe(start);
    expect(lan.midnights(start + 60_000, end + 60_000)).toEqual([end]);
    // A week back over the change is still seven calendar days, to local midnight.
    const week = lan.daysBefore(new Date(2026, 10, 5, 14).getTime(), 6);
    expect(new Date(week).getDate()).toBe(30);
    expect(new Date(week).getHours()).toBe(0);
  });
});
