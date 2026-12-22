import { describe, expect, it } from "vitest";

import {
  HISTORY_MS,
  fromView,
  gridColumns,
  gridCovers,
  planGrid,
  spanLabel,
  stepFor,
  toView,
} from "./vitalsWindow";

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
// A box clock on a whole day, so whole steps are easy to read.
const now = 1_800_000 * DAY + 12 * HOUR + 30_000;

describe("the window's columns", () => {
  it("cuts the presets as the ranges were: 15m in 10 s columns, a week in 2 h ones", () => {
    expect(stepFor(15 * MIN, now - 30 * MIN, now)).toBe(10_000);
    expect(stepFor(HOUR, now - 2 * HOUR, now)).toBe(30_000);
    expect(stepFor(7 * DAY, now - 7 * DAY, now)).toBe(7_200_000);
  });

  it("zooming in cuts finer columns, down to what the record still holds there", () => {
    expect(stepFor(2 * MIN, now - 4 * MIN, now)).toBe(1000);
    // Five days back the box kept minute buckets, not seconds.
    expect(stepFor(2 * MIN, now - 5 * DAY, now)).toBe(MIN);
  });

  it("loads a window's width either side of a window in the past", () => {
    const g = planGrid({ spanMs: HOUR, endMs: now - DAY }, now);
    expect(g.stepMs).toBe(30_000);
    // On whole steps, the window's hour and an hour either side.
    expect(g.startMs % g.stepMs).toBe(0);
    expect(now - DAY - 2 * HOUR - g.startMs).toBeGreaterThanOrEqual(0);
    expect(now - DAY - 2 * HOUR - g.startMs).toBeLessThan(g.stepMs);
    expect((g.endMs ?? 0) - (now - DAY + HOUR)).toBeGreaterThanOrEqual(0);
    expect((g.endMs ?? 0) - (now - DAY + HOUR)).toBeLessThan(g.stepMs);
    expect(g.ring).toBe(false);
  });

  it("follows now when the window does, from the ring when it holds all of it", () => {
    const g = planGrid({ spanMs: 15 * MIN, endMs: null }, now);
    expect(g.endMs).toBeNull();
    expect(g.ring).toBe(true);
    expect(gridColumns(g, now)).toBe(181);
  });

  it("never reaches back past thirty days", () => {
    const g = planGrid({ spanMs: HOUR, endMs: now - HISTORY_MS + HOUR / 2 }, now);
    expect(g.startMs).toBeGreaterThanOrEqual(now - HISTORY_MS - g.stepMs);
  });
});

describe("what one read of the box can hold", () => {
  it("never asks for more than the box serves, for any preset or a wide past window", () => {
    for (const win of [
      { spanMs: 7 * DAY, endMs: null },
      { spanMs: 3 * DAY, endMs: now - 10 * DAY },
      { spanMs: 2.5 * DAY, endMs: now - 10 * DAY },
      { spanMs: HOUR, endMs: null },
    ]) {
      const g = planGrid(win, now);
      expect(gridColumns(g, now)).toBeLessThanOrEqual(400);
      expect(gridColumns(g, now) * g.stepMs).toBeLessThanOrEqual(8 * DAY);
    }
  });

  it("re-cuts a 1h grid following now before it grows past 400 columns", () => {
    const win = { spanMs: HOUR, endMs: null };
    const g = planGrid(win, now);
    expect(gridCovers(g, win, now + 70 * MIN)).toBe(true);
    expect(gridCovers(g, win, now + 85 * MIN)).toBe(false);
  });
});

describe("re-reading after a move", () => {
  const win = { spanMs: HOUR, endMs: now - DAY };
  const g = planGrid(win, now);

  it("keeps the grid while the window stays inside it", () => {
    expect(gridCovers(g, { spanMs: HOUR, endMs: now - DAY - 30 * MIN }, now)).toBe(true);
  });

  it("re-reads once the window leaves it, or is zoomed to a finer step", () => {
    expect(gridCovers(g, { spanMs: HOUR, endMs: now - DAY - 3 * HOUR }, now)).toBe(false);
    expect(gridCovers(g, { spanMs: 10 * MIN, endMs: now - DAY }, now)).toBe(false);
  });

  it("re-reads a grid following now once it has grown long", () => {
    const live = planGrid({ spanMs: 15 * MIN, endMs: null }, now);
    expect(gridCovers(live, { spanMs: 15 * MIN, endMs: null }, now + 10 * MIN)).toBe(true);
    expect(gridCovers(live, { spanMs: 15 * MIN, endMs: null }, now + 40 * MIN)).toBe(false);
  });
});

describe("the window in columns and back", () => {
  it("round-trips a window in the past", () => {
    const win = { spanMs: HOUR, endMs: now - DAY };
    const g = planGrid(win, now);
    const back = fromView(toView(win, g, now), g, now);
    expect(back.spanMs).toBeCloseTo(HOUR);
    expect(back.endMs).toBeCloseTo(now - DAY);
  });

  it("a window dragged to the newest column follows now again", () => {
    const g = planGrid({ spanMs: 15 * MIN, endMs: null }, now);
    const v = toView({ spanMs: 15 * MIN, endMs: null }, g, now);
    expect(v.to).toBe(gridColumns(g, now));
    expect(fromView(v, g, now).endMs).toBeNull();
  });
});

describe("spanLabel", () => {
  it("names a window as the pills do", () => {
    expect(spanLabel(15 * MIN)).toBe("15m");
    expect(spanLabel(90 * MIN)).toBe("1h 30m");
    expect(spanLabel(24 * HOUR)).toBe("24h");
    expect(spanLabel(7 * DAY)).toBe("7d");
  });
});
