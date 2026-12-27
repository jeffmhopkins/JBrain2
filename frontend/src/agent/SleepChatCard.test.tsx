import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { type CardRun, SleepChatCard, groupWakeUps, wakeUpRuns } from "./SleepChatCard";
import { ToolView } from "./views/registry";

// The owner's real Dec 27 night from 03:00 on (local times, so the test reads the same in any
// zone): eight short wake-ups 3:58 to 5:17, one at 5:51, and the last few minutes in bed.
const TAIL: [string, string, string][] = [
  ["22:59", "23:06", "awake"],
  ["23:06", "03:58", "light"],
  ["03:58", "04:09", "awake"],
  ["04:09", "04:15", "light"],
  ["04:15", "04:20", "awake"],
  ["04:20", "04:22", "light"],
  ["04:22", "04:29", "awake"],
  ["04:29", "04:30", "light"],
  ["04:30", "04:38", "awake"],
  ["04:38", "04:39", "light"],
  ["04:39", "04:46", "awake"],
  ["04:46", "04:47", "light"],
  ["04:47", "04:52", "awake"],
  ["04:52", "05:02", "light"],
  ["05:02", "05:10", "awake"],
  ["05:10", "05:11", "light"],
  ["05:11", "05:17", "awake"],
  ["05:17", "05:51", "light"],
  ["05:51", "05:58", "awake"],
  ["05:58", "07:07", "light"],
  ["07:07", "07:09", "awake"],
];
const at = (hm: string) => (hm >= "12:00" ? `2026-12-26T${hm}:00` : `2026-12-27T${hm}:00`);
const runs = TAIL.map(([a, b, band]) => ({ start: at(a), end: at(b), band }));
const night = {
  night: "2026-12-27",
  start_at: at("22:59"),
  end_at: at("07:09"),
  asleep_min: 417,
  awake_min: 73,
  light_min: 312,
  deep_min: 74,
  rem_min: 31,
  wake_ups: 9,
  runs,
};

describe("SleepChatCard", () => {
  it("draws one night with its stages, wake-ups and the box's comparison", () => {
    render(
      <SleepChatCard
        data={{ kind: "night", nights: [night], others: { count: 2, asleep_min: 372 } }}
      />,
    );
    expect(screen.getByText("6h 57m")).toBeTruthy();
    expect(screen.getByText("Deep 1h 14m")).toBeTruthy();
    expect(screen.getByText("45m more")).toBeTruthy();
    expect(screen.getByText(/Woke 9 times/).textContent).toContain(
      "the 6h 12m average of the other 2 nights",
    );
    // No tabs: the card is one view.
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("groups close wake-ups so the restless stretch reads as one line", () => {
    const parsed: CardRun[] = runs.map((r) => ({
      start: Date.parse(r.start),
      end: Date.parse(r.end),
      band: r.band as CardRun["band"],
    }));
    const wakes = wakeUpRuns(parsed);
    expect(wakes).toHaveLength(9); // lying awake at bedtime and the last two minutes aren't
    const groups = groupWakeUps(wakes);
    expect(groups.map((g) => [g.count, g.minutes])).toEqual([
      [8, 57],
      [1, 7],
    ]);
    render(<SleepChatCard data={{ kind: "wakeups", nights: [night] }} />);
    expect(screen.getByText("9 times")).toBeTruthy();
    expect(screen.getByText(/8 wake-ups/)).toBeTruthy();
    expect(screen.getByText("57m")).toBeTruthy();
  });

  it("draws several nights as schedule rows or a trend, in h m", () => {
    const earlier = { ...night, night: "2026-12-26", asleep_min: 305, runs: [] };
    const { unmount } = render(
      <SleepChatCard data={{ kind: "nights", nights: [earlier, night] }} />,
    );
    expect(screen.getByText("6h 01m")).toBeTruthy(); // the average, never "6.0"
    expect(screen.getByText("5h 05m")).toBeTruthy();
    unmount();
    render(<SleepChatCard data={{ kind: "trend", nights: [earlier, night] }} />);
    expect(screen.getByText("5h 05m – 6h 57m")).toBeTruthy();
    expect(screen.getByText("6h57m")).toBeTruthy();
  });

  it("compares this week with last", () => {
    const week = (first: string, last: string, asleep: number, wakes: number) => ({
      first,
      last,
      asleep_min: asleep,
      deep_min: 70,
      rem_min: 40,
      awake_min: 50,
      wake_ups: wakes,
    });
    render(
      <SleepChatCard
        data={{
          kind: "compare",
          weeks: {
            this: week("2026-12-21", "2026-12-27", 391, 3.1),
            prior: week("2026-12-14", "2026-12-20", 369, 4),
          },
        }}
      />,
    );
    expect(screen.getByText("+22m")).toBeTruthy();
    expect(screen.getByText("3.1 a night")).toBeTruthy();
  });

  it("says so instead of drawing a card it can't", () => {
    render(<SleepChatCard data={{ kind: "trend", nights: [night] }} />);
    expect(screen.getByText("No sleep to show.")).toBeTruthy();
  });

  it("is the registry's sleep_card view", () => {
    render(
      <ToolView
        payload={{
          view: "sleep_card",
          surface: "inline",
          data: { kind: "night", nights: [night] },
          refs: [],
        }}
      />,
    );
    expect(screen.getByText("6h 57m")).toBeTruthy();
  });
});
