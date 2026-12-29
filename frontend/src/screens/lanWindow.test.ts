import { describe, expect, it } from "vitest";
import { DAY, HOUR, MINUTE, daysBefore } from "./lanTime";
import {
  DEVICE_HISTORY,
  MIN_SPAN,
  dayBounds,
  dayWindow,
  daysAgo,
  laneWindow,
  lateNames,
  overviewBounds,
  overviewSpan,
  overviewWindow,
  readRange,
  shareHint,
  spansSince,
  tickStep,
} from "./lanWindow";

// Local 2:40 PM on a Tuesday, as the mock's clock reads.
const NOW = new Date(2026, 11, 29, 14, 40).getTime();

describe("the overview's window", () => {
  it("is the preset until pinched or dragged", () => {
    expect(overviewSpan(null, "24h", NOW)).toEqual({
      from: NOW - DAY,
      to: NOW,
      shareFrom: NOW - DAY,
      following: true,
    });
    const week = overviewSpan(null, "7d", NOW);
    expect(week.from).toBe(daysBefore(NOW, 6));
    // The share is the box's 7 days, further back than the axis's midnight.
    expect(week.shareFrom).toBe(NOW - 7 * DAY);
  });

  it("follows now while it reaches now, and stays put in the past", () => {
    expect(overviewSpan({ spanMs: 2 * HOUR, endMs: null }, "24h", NOW)).toEqual({
      from: NOW - 2 * HOUR,
      to: NOW,
      shareFrom: NOW - 2 * HOUR,
      following: true,
    });
    const past = overviewSpan({ spanMs: HOUR, endMs: NOW - 5 * HOUR }, "24h", NOW);
    expect(past).toMatchObject({ from: NOW - 6 * HOUR, following: false });
    expect(overviewWindow({ from: NOW - HOUR, to: NOW - 200 }, NOW)).toEqual({
      spanMs: HOUR - 200,
      endMs: null,
    });
    expect(overviewWindow({ from: NOW - 3 * HOUR, to: NOW - HOUR }, NOW).endMs).toBe(NOW - HOUR);
  });

  it("is held to 15 minutes to 7 days, within the week the box reads", () => {
    expect(overviewBounds(NOW)).toEqual({
      lo: NOW - 7 * DAY,
      hi: NOW,
      minSpan: 15 * MINUTE,
      maxSpan: 7 * DAY,
    });
  });

  it("reads the week once the window reaches back past a day", () => {
    expect(readRange("24h", null, NOW)).toBe("24h");
    expect(readRange("24h", { spanMs: 2 * HOUR, endMs: null }, NOW)).toBe("24h");
    expect(readRange("24h", { spanMs: 2 * HOUR, endMs: NOW - 23 * HOUR }, NOW)).toBe("7d");
    expect(readRange("7d", { spanMs: HOUR, endMs: null }, NOW)).toBe("7d");
  });

  it("spaces the ticks to the window, and names days past two of them", () => {
    expect(tickStep(DAY)).toBe(360);
    expect(tickStep(MIN_SPAN)).toBe(5);
    expect(tickStep(2 * HOUR)).toBe(30);
    expect(tickStep(3 * DAY)).toBeNull();
  });
});

describe("the share's hint", () => {
  it("says a device watched for less of the range is counted since then", () => {
    const devices = [
      { name: "Jeff's Pixel", created: NOW - 9 * HOUR },
      { name: "Living room TV", created: NOW - 9 * DAY },
    ];
    const late = lateNames(devices, NOW - DAY, NOW);
    expect(late).toEqual(["Jeff's Pixel"]);
    expect(shareHint("24h", false, late)).toBe(
      "The share is over the last 24 hours; for Jeff's Pixel, since you started watching it.",
    );
    expect(shareHint("7d", false, [])).toBe("The share is over the last 7 days.");
    expect(shareHint("24h", true, ["A", "B", "C"])).toBe(
      "The share is over the time shown; for A, B and C, since you started watching them.",
    );
  });
});

describe("a device's day lanes", () => {
  it("are today midnight to midnight, each lane a day earlier", () => {
    const top = dayWindow(null, NOW);
    expect(top).toEqual({ from: daysBefore(NOW, 0), to: daysBefore(NOW, -1) });
    expect(laneWindow(top, 2)).toEqual({ from: daysBefore(NOW, 2), to: daysBefore(NOW, 1) });
    expect(daysAgo(laneWindow(top, 2), NOW)).toBe(2);
  });

  it("zoom together on the clock: a window keeps its clock times on every day", () => {
    const top = { from: NOW - 2 * HOUR, to: NOW };
    const lane = laneWindow(top, 3);
    expect(new Date(lane.from).getHours()).toBe(12);
    expect(new Date(lane.to).getDate()).toBe(26);
    expect(daysAgo(lane, NOW)).toBe(3);
  });

  it("go back until the bottom lane reaches the oldest stretch kept, a day wide at most", () => {
    const b = dayBounds(NOW, 7);
    expect(b.lo).toBe(NOW - DEVICE_HISTORY + 6 * DAY);
    expect(b.hi).toBe(daysBefore(NOW, -1));
    expect(b.maxSpan).toBe(DAY);
    expect(b.minSpan).toBe(15 * MINUTE);
  });

  it("read stretches from the bottom lane's midnight, at least the week, at most a month", () => {
    expect(spansSince(dayWindow(null, NOW), NOW, 7)).toBe(NOW - 7 * DAY);
    const back = { from: NOW - 10 * DAY, to: NOW - 10 * DAY + HOUR };
    expect(spansSince(back, NOW, 7)).toBe(daysBefore(NOW, 16));
    const far = { from: NOW - 40 * DAY, to: NOW - 40 * DAY + HOUR };
    expect(spansSince(far, NOW, 7)).toBe(NOW - DEVICE_HISTORY);
  });
});
