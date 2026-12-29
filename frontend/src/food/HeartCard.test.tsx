import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { HeartCard } from "./HeartCard";
import type { HeartLine } from "./types";

afterEach(() => vi.restoreAllMocks());

const DATE = "2026-12-28";

function line(samples: number): HeartLine {
  return {
    date: DATE,
    resting_bpm: 72,
    min_bpm: 59,
    avg_bpm: 75,
    max_bpm: 135,
    samples: Array.from({ length: samples }, (_, m) => ({
      at: new Date(2026, 11, 28, 6, m).toISOString(),
      bpm: 60 + (m % 20),
    })),
  };
}

describe("Today's heart rate card", () => {
  it("shows resting against the 7-day, the day's line and its range, and opens the day", async () => {
    vi.spyOn(api, "foodHeartDay").mockResolvedValue(line(120));
    const open = vi.fn();
    render(<HeartCard date={DATE} restingBpm={72} restingAvg7={73.2} onOpen={open} />);
    const card = screen.getByRole("region", { name: "Heart rate" });
    expect(card).toHaveTextContent("72bpm resting");
    expect(within(card).getByText("7-day 73")).toBeInTheDocument();
    await waitFor(() =>
      expect(within(card).getByTestId("fh-line").getAttribute("d")).toMatch(/^M/),
    );
    expect(card).toHaveTextContent("Lowest 59 · highest 135");
    fireEvent.click(within(card).getByRole("button", { name: "See the day" }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("breaks the line where the watch was off, rather than curve across the gap", async () => {
    const gapped = line(30);
    gapped.samples = [
      ...gapped.samples,
      ...Array.from({ length: 30 }, (_, m) => ({
        at: new Date(2026, 11, 28, 9, m).toISOString(),
        bpm: 70,
      })),
    ];
    vi.spyOn(api, "foodHeartDay").mockResolvedValue(gapped);
    render(<HeartCard date={DATE} restingBpm={72} onOpen={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("fh-line").getAttribute("d")).toMatch(/^M/));
    expect(screen.getByTestId("fh-line").getAttribute("d")?.match(/M/g)).toHaveLength(2);
  });

  it("keeps its resting rate when the line won't load, and hides with neither", async () => {
    const read = vi.spyOn(api, "foodHeartDay").mockRejectedValue(new Error("502"));
    const { rerender } = render(<HeartCard date={DATE} restingBpm={70} onOpen={() => {}} />);
    await waitFor(() => expect(read).toHaveBeenCalled());
    expect(screen.getByRole("region", { name: "Heart rate" })).toHaveTextContent("70bpm resting");
    expect(screen.queryByTestId("fh-line")).toBeNull();
    rerender(<HeartCard date="2026-12-27" restingBpm={null} onOpen={() => {}} />);
    await waitFor(() => expect(screen.queryByRole("region")).toBeNull());
  });

  it("reads the day again when it is refreshed", async () => {
    const read = vi.spyOn(api, "foodHeartDay").mockResolvedValue(line(10));
    const { rerender } = render(<HeartCard date={DATE} restingBpm={72} onOpen={() => {}} />);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
    rerender(<HeartCard date={DATE} restingBpm={72} refresh={1} onOpen={() => {}} />);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  });
});
