import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { HeartDaySheet, dayBounds, dayPoints } from "./HeartDaySheet";
import { shiftDate } from "./format";
import type { HeartLine } from "./types";

afterEach(() => vi.restoreAllMocks());

const DATE = "2026-12-26";
const atMin = (m: number) => new Date(new Date(2026, 11, 26).getTime() + m * 60_000);

function lineOf(bpm: (m: number) => number, minutes = 1440): HeartLine {
  return {
    date: DATE,
    resting_bpm: 58,
    min_bpm: 50,
    avg_bpm: 72,
    max_bpm: 140,
    samples: Array.from({ length: minutes }, (_, m) => ({
      at: atMin(m).toISOString(),
      bpm: bpm(m),
    })),
  };
}

describe("the day's heart rate", () => {
  it("runs midnight to midnight by the clock, 23 or 25 hours on a DST day", () => {
    expect(dayBounds(DATE).minutes).toBe(1440);
    // Whatever zone the tests run in, the span is the clock's own midnights.
    const { t0, t1, minutes } = dayBounds("2026-11-01");
    expect(minutes).toBe((t1.getTime() - t0.getTime()) / 60000);
    expect([t0.getHours(), t1.getHours(), t1.getDate()]).toEqual([0, 0, 2]);
  });

  it("says a failed read failed, not that the day is empty", async () => {
    vi.spyOn(api, "foodHeartDay").mockRejectedValue(new Error("502"));
    render(<HeartDaySheet date={DATE} onClose={() => {}} />);
    expect(await screen.findByText("Couldn't load this day's heart rate")).toBeInTheDocument();
  });

  it("places each slice by minutes after the day's local midnight", () => {
    const pts = dayPoints(
      DATE,
      lineOf(() => 60, 3),
    );
    expect(pts.map((p) => p.m)).toEqual([0, 1, 2]);
  });

  it("draws the day by the minute, with its figures and peak, and reads the minute held", async () => {
    // A walk at 8:00 is the day's peak.
    const line = lineOf((m) => (m >= 480 && m < 490 ? 140 : 60));
    vi.spyOn(api, "foodHeartDay").mockResolvedValue(line);
    render(<HeartDaySheet date={DATE} onClose={() => {}} />);
    const chart = await screen.findByRole("img", {
      name: "Heart rate through the day, 50 to 140 bpm",
    });
    expect(within(chart).getByTestId("hd-line").getAttribute("d")).toMatch(/^M/);
    expect(chart).toHaveTextContent("▲ 140");
    expect(screen.getByText("58")).toBeInTheDocument();
    expect(screen.getByText("lowest").previousSibling).toHaveTextContent("50");
    expect(screen.getByText("highest").previousSibling).toHaveTextContent("140");
    const touch = chart.parentElement as HTMLElement;
    touch.getBoundingClientRect = () => ({ left: 0, width: 340, top: 0, height: 170 }) as DOMRect;
    // 8:05 is 485 of 1,440 minutes across 340 px.
    const x = (485.5 / 1440) * 340;
    fireEvent.pointerDown(touch, { clientX: x, pointerId: 1 });
    fireEvent.pointerUp(touch, { clientX: x, pointerId: 1 });
    expect(await screen.findByTestId("hd-held")).toHaveTextContent("140 bpm");
  });

  it("says so for a day with no heart rate, and steps to the day before", async () => {
    const read = vi.spyOn(api, "foodHeartDay").mockResolvedValue({
      date: DATE,
      resting_bpm: null,
      min_bpm: null,
      avg_bpm: null,
      max_bpm: null,
      samples: [],
    });
    render(<HeartDaySheet date={DATE} onClose={() => {}} />);
    expect(await screen.findByText("No heart rate on record for this day")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Day before" }));
    await waitFor(() =>
      expect(read).toHaveBeenLastCalledWith(
        shiftDate(DATE, -1),
        expect.any(Number),
        expect.any(Number),
      ),
    );
  });
});
