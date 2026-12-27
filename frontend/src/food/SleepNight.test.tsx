import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { SleepNight, nightFacts, stretches } from "./SleepNight";
import { localDate, shiftDate } from "./format";
import type { FoodDay, Night, TrendDay } from "./types";

afterEach(() => vi.restoreAllMocks());

const at = (h: number, m = 0) => new Date(2026, 11, h < 12 ? 26 : 25, h, m).toISOString();

const night: Night = {
  night: "2026-12-26",
  start_at: at(23),
  end_at: at(7),
  asleep_min: 440,
  awake_min: 40,
  light_min: 250,
  deep_min: 100,
  rem_min: 90,
  sessions: 1,
  stages: [
    { start: at(23), end: at(23, 15), stage: "awake" },
    { start: at(23, 15), end: at(0), stage: "light" },
    { start: at(0), end: at(1), stage: "deep" },
    { start: at(1), end: at(1, 40), stage: "deep" },
    { start: at(1, 40), end: at(2), stage: "awake_in_bed" },
    { start: at(2), end: at(3), stage: "sleeping" },
    { start: at(3), end: at(4, 30), stage: "rem" },
    { start: at(4, 30), end: at(7), stage: "light" },
  ],
  source: "com.watch.app",
};

describe("the night's lanes", () => {
  it("folds Health Connect's stages into four lanes and merges neighbours in one", () => {
    const list = stretches(night);
    expect(list.map((x) => x.lane)).toEqual([
      "awake",
      "light",
      "deep",
      "awake",
      "light",
      "rem",
      "light",
    ]);
    expect(list[2]).toEqual({ lane: "deep", s: 60, e: 160 });
    expect(stretches({ ...night, stages: [] })).toEqual([]);
  });

  it("counts falling asleep and the wake-ups between sleep", () => {
    expect(nightFacts(stretches(night))).toEqual({ toSleep: 15, wakes: 1, inBed: 480 });
  });
});

describe("SleepNight", () => {
  const recent: TrendDay[] = Array.from({ length: 10 }, (_, i) => ({
    date: shiftDate("2026-12-26", -i - 1),
    kcal: null,
    meals: 0,
    protein_g: null,
    carbs_g: null,
    fat_g: null,
    burned_kcal: null,
    deep_min: 80,
    light_min: 260,
    rem_min: 100,
    awake_min: 30,
  }));

  it("draws a block per stretch with its lane's total, the night's numbers and the comparison", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue({ sleep: night } as unknown as FoodDay);
    render(<SleepNight date="2026-12-26" recent={recent} onClose={() => {}} />);
    const lanes = await screen.findByRole("img", { name: "Sleep stages through the night" });
    expect(within(lanes).getAllByTestId("sn-block")).toHaveLength(7);
    expect(lanes).toHaveTextContent("Deep · 1h 40m");
    expect(screen.getByText("7h 20m")).toBeInTheDocument();
    expect(screen.getByText("8h 00m")).toBeInTheDocument();
    expect(screen.getByText("92%")).toBeInTheDocument();
    expect(screen.getByText("15m")).toBeInTheDocument();
    expect(screen.getByText("1×")).toBeInTheDocument();
    expect(screen.getByText("Against your last 10 nights")).toBeInTheDocument();
  });

  it("reads a stretch from a tap and steps to the night before", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue({ sleep: night } as unknown as FoodDay);
    render(<SleepNight date="2026-12-26" recent={[]} onClose={() => {}} />);
    const lanes = await screen.findByRole("img", { name: "Sleep stages through the night" });
    const touch = lanes.parentElement as HTMLElement;
    touch.getBoundingClientRect = () => ({ left: 0, width: 340, top: 0, height: 240 }) as DOMRect;
    // 100 of 340 px is about 2h20m in: the deep stretch.
    fireEvent.pointerDown(touch, { clientX: 100, pointerId: 1 });
    fireEvent.pointerUp(touch, { clientX: 100, pointerId: 1 });
    expect(await screen.findByRole("status")).toHaveTextContent("Deep 1h 40m");
    expect(screen.queryByText(/Against your last/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Night before" }));
    await waitFor(() => expect(day).toHaveBeenLastCalledWith("2026-12-25", expect.any(Number)));
  });

  it("draws the night's heart rate on the lanes' clock and reads the slice held", async () => {
    const heart_samples = [0, 30, 60, 90, 150, 240, 480].map((m, i) => ({
      at: new Date(Date.parse(at(23)) + m * 60_000).toISOString(),
      bpm: [70, 58, 49, 51, 60, 64, 66][i] as number,
    }));
    vi.spyOn(api, "foodDay").mockResolvedValue({
      sleep: night,
      heart_samples,
    } as unknown as FoodDay);
    render(<SleepNight date="2026-12-26" recent={[]} onClose={() => {}} />);
    const line = await screen.findByRole("img", { name: "Heart rate overnight, lowest 49 bpm" });
    expect(within(line).getByTestId("sn-heart-line").getAttribute("d")).toMatch(/^M/);
    expect(line).toHaveTextContent("▼ 49 bpm");
    const lanes = screen.getByRole("img", { name: "Sleep stages through the night" });
    const touch = lanes.parentElement as HTMLElement;
    touch.getBoundingClientRect = () => ({ left: 0, width: 340, top: 0, height: 240 }) as DOMRect;
    // 64 of 340 px is 90 minutes into the 8-hour night.
    fireEvent.pointerDown(touch, { clientX: 63.75, pointerId: 1 });
    fireEvent.pointerUp(touch, { clientX: 63.75, pointerId: 1 });
    expect(await screen.findByTestId("sn-heart-held")).toHaveTextContent("51 bpm");
  });

  it("leaves the heart line out with fewer than two slices", async () => {
    const heart_samples = [{ at: at(1), bpm: 55 }];
    vi.spyOn(api, "foodDay").mockResolvedValue({
      sleep: night,
      heart_samples,
    } as unknown as FoodDay);
    render(<SleepNight date="2026-12-26" recent={[]} onClose={() => {}} />);
    await screen.findByRole("img", { name: "Sleep stages through the night" });
    expect(screen.queryByRole("img", { name: /Heart rate overnight/ })).toBeNull();
  });

  it("reads the recent nights itself when opened from Today, comparing only earlier ones", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue({ sleep: night } as unknown as FoodDay);
    const later = { ...(recent[0] as TrendDay), date: "2026-12-27" };
    const read = vi
      .spyOn(api, "foodTrends")
      .mockResolvedValue({ days: [...recent, later], weights: [], weight_avg7: [], unit: "lb" });
    render(<SleepNight date="2026-12-26" onClose={() => {}} />);
    expect(await screen.findByText("Against your last 10 nights")).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith(60, expect.any(Number));
  });

  it("says when there is no night, and stops at today", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue({ sleep: null } as unknown as FoodDay);
    render(<SleepNight date={localDate()} recent={[]} onClose={() => {}} />);
    expect(await screen.findByText("No sleep on record for this night")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Night after" })).toBeDisabled();
    expect(screen.getByText("Last night")).toBeInTheDocument();
  });
});
