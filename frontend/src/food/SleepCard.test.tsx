import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { LogTab } from "./LogTab";
import { SleepCard } from "./SleepCard";
import { TrendsView } from "./TrendsView";
import { localDate, shiftDate } from "./format";
import type { FoodTrends, Night } from "./types";

afterEach(() => vi.restoreAllMocks());

const night: Night = {
  night: "2026-12-26",
  start_at: "2026-12-25T23:10:00",
  end_at: "2026-12-26T06:50:00",
  asleep_min: 438,
  awake_min: 22,
  light_min: 240,
  deep_min: 108,
  rem_min: 90,
  sessions: 1,
  stages: [
    { start: "2026-12-25T23:10:00", end: "2026-12-26T01:10:00", stage: "light" },
    { start: "2026-12-26T01:10:00", end: "2026-12-26T02:58:00", stage: "deep" },
    { start: "2026-12-26T02:58:00", end: "2026-12-26T03:20:00", stage: "awake" },
    { start: "2026-12-26T03:20:00", end: "2026-12-26T06:50:00", stage: "rem" },
  ],
  source: "com.watch.app",
};

describe("SleepCard (F5)", () => {
  it("shows asleep time, bed to wake, the stages bar and the resting rate", () => {
    render(<SleepCard sleep={night} restingBpm={58} isToday />);
    const card = screen.getByRole("region", { name: "Sleep and heart rate" });
    expect(within(card).getByText("Last night")).toBeInTheDocument();
    expect(within(card).getByText("7h 18m")).toBeInTheDocument();
    expect(card).toHaveTextContent("11:10 PM6:50 AM");
    const bar = within(card).getByRole("img", { name: /Stages: deep 1h 48m/ });
    expect(bar.querySelectorAll(".food-stage")).toHaveLength(4);
    expect(bar.querySelector(".food-stage-awake")).not.toBeNull();
    expect(card).toHaveTextContent("Resting heart rate 58 bpm");
    expect(card).not.toHaveTextContent("vs 7-day");
  });

  it("sets the night and the resting rate against the 7 before", () => {
    const { rerender } = render(
      <SleepCard sleep={night} restingBpm={71} asleepAvg7={412} restingAvg7={66.6} isToday />,
    );
    const card = screen.getByRole("region", { name: "Sleep and heart rate" });
    expect(within(card).getByText("+26m vs 7-day")).toBeInTheDocument();
    expect(card).toHaveTextContent("Resting heart rate 71 bpm · 7-day 67");
    rerender(<SleepCard sleep={night} restingBpm={null} asleepAvg7={480} isToday />);
    expect(screen.getByText("−42m vs 7-day")).toBeInTheDocument();
  });

  it("opens the night from anywhere on the card, once there are stages to show", () => {
    const open = vi.fn();
    const { rerender } = render(<SleepCard sleep={night} restingBpm={58} isToday onOpen={open} />);
    fireEvent.click(screen.getByRole("button", { name: "See the night" }));
    expect(open).toHaveBeenCalledTimes(1);
    rerender(<SleepCard sleep={{ ...night, stages: [] }} restingBpm={58} isToday onOpen={open} />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows the resting rate alone, and nothing with neither", () => {
    const { rerender } = render(<SleepCard sleep={null} restingBpm={61} isToday={false} />);
    expect(screen.queryByText("Last night")).toBeNull();
    expect(screen.getByText("61 bpm")).toBeInTheDocument();
    rerender(<SleepCard sleep={null} restingBpm={null} isToday />);
    expect(screen.queryByRole("region")).toBeNull();
  });
});

function trends(): FoodTrends {
  const today = localDate();
  const days = Array.from({ length: 42 }, (_, i) => ({
    date: shiftDate(today, i - 41),
    kcal: 2200,
    meals: 3,
    protein_g: 90,
    carbs_g: null,
    fat_g: null,
    burned_kcal: null,
    asleep_min: i === 41 ? 450 : i % 2 ? 420 : null,
    resting_bpm: 58,
  }));
  return { days, weights: [], weight_avg7: [], unit: "lb" };
}

describe("Trends sleep row (F5)", () => {
  it("bands hours asleep with the nightly average and the shortest to longest night", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends());
    render(<TrendsView onBack={() => {}} />);
    const sleep = await screen.findByRole("region", { name: "Sleep" });
    // Twenty nights of 7h and last night's 7h 30m.
    expect(within(sleep).getByText("7h 01m")).toBeInTheDocument();
    expect(within(sleep).getByText("7h 00m – 7h 30m")).toBeInTheDocument();
    expect(within(sleep).getByRole("img", { name: "Hours asleep" })).toBeInTheDocument();
  });

  it("hides the row and Slept when no night is on record", async () => {
    const none = trends();
    for (const d of none.days) d.asleep_min = null;
    vi.spyOn(api, "foodTrends").mockResolvedValue(none);
    render(<TrendsView onBack={() => {}} />);
    await screen.findByRole("region", { name: "Calories" });
    expect(screen.queryByRole("region", { name: "Sleep" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Clear sleep" })).toBeNull();
  });

  it("clears sleep from the box behind a second tap", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends());
    const clear = vi.spyOn(api, "foodClearSleep").mockResolvedValue();
    render(<TrendsView onBack={() => {}} />);
    const button = await screen.findByRole("button", { name: "Clear sleep" });
    fireEvent.click(button);
    expect(clear).not.toHaveBeenCalled();
    fireEvent.click(button);
    expect(clear).toHaveBeenCalledTimes(1);
  });
});

describe("Log sleep (F5)", () => {
  it("filters to nights, read only", async () => {
    const read = vi.spyOn(api, "foodLog").mockResolvedValue({
      days: [
        {
          date: "2026-12-26",
          meals: [],
          weights: [],
          burned_kcal: null,
          sleep: night,
          resting_bpm: 58,
        },
      ],
      next_before: null,
    });
    render(<LogTab onOpenMeal={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sleep" }));
    expect(read).toHaveBeenLastCalledWith(expect.any(Number), { kinds: ["sleep"] });
    const row = await screen.findByText("7h 18m");
    expect(row.closest("button")).toBeNull();
    // All asks for nights too.
    expect(read.mock.calls[0]?.[1]).toEqual({ kinds: ["meal", "weight", "review", "sleep"] });
  });
});

describe("Log filter bar", () => {
  it("is the house pick-one bar, the picked filter pressed and tinted", async () => {
    vi.spyOn(api, "foodLog").mockResolvedValue({ days: [], next_before: null });
    render(<LogTab onOpenMeal={() => {}} />);
    const bar = screen.getByRole("group", { name: "Show" });
    expect(bar).toHaveClass("seg-row", "pick-one");
    const all = within(bar).getByRole("button", { name: "All" });
    const review = within(bar).getByRole("button", { name: "Review" });
    expect(all).toHaveAttribute("aria-pressed", "true");
    expect(all).toHaveClass("seg", "seg-on");
    expect(review).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(review);
    expect(review).toHaveAttribute("aria-pressed", "true");
    expect(review).toHaveClass("seg-on");
    expect(all).not.toHaveClass("seg-on");
    expect(await screen.findByText("Nothing is waiting for review.")).toBeInTheDocument();
  });
});

describe("SleepCard waiting for last night", () => {
  it("says last night isn't in yet on today, with Check again, when the phone syncs sleep", () => {
    const check = vi.fn();
    render(<SleepCard sleep={null} restingBpm={null} isToday onCheckAgain={check} />);
    const card = screen.getByRole("region", { name: "Sleep and heart rate" });
    expect(card).toHaveTextContent("Not in from your watch yet");
    fireEvent.click(within(card).getByRole("button", { name: "Check again" }));
    expect(check).toHaveBeenCalledTimes(1);
  });

  it("stays hidden on another day, or when the phone doesn't sync sleep", () => {
    const { container } = render(
      <SleepCard sleep={null} restingBpm={null} isToday={false} onCheckAgain={() => {}} />,
    );
    expect(container).toBeEmptyDOMElement();
    const plain = render(<SleepCard sleep={null} restingBpm={null} isToday />);
    expect(plain.container).toBeEmptyDOMElement();
  });
});
