import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { TrendsView } from "./TrendsView";
import { localDate, shiftDate } from "./format";
import type { FoodTrends } from "./types";

afterEach(() => vi.restoreAllMocks());

function trends(count: number): FoodTrends {
  const today = localDate();
  const days = Array.from({ length: count }, (_, i) => {
    const date = shiftDate(today, i - count + 1);
    const kcal = i % 10 === 3 ? null : 2200;
    return {
      date,
      kcal,
      meals: kcal === null ? 0 : 3,
      protein_g: kcal === null ? null : 90,
      carbs_g: null,
      fat_g: null,
    };
  });
  const first = days[0]?.date ?? today;
  return {
    days,
    weights: [
      { id: "w1", note_id: "n1", measured_at: `${first}T07:00:00`, value: 186.8, unit: "lb" },
      { id: "w2", note_id: "n2", measured_at: `${today}T07:00:00`, value: 183.4, unit: "lb" },
    ],
    weight_avg7: [
      { date: first, value: 186.5 },
      { date: today, value: 183.6 },
    ],
    unit: "lb",
  };
}

describe("TrendsView", () => {
  it("shows six weeks by default: the weight's move, the daily average and the stats", async () => {
    const read = vi.spyOn(api, "foodTrends").mockResolvedValue(trends(42));
    render(<TrendsView onBack={() => {}} />);
    const weight = await screen.findByRole("region", { name: "Weight" });
    expect(read).toHaveBeenCalledWith(42, expect.any(Number));
    expect(within(weight).getByText("183.6")).toBeInTheDocument();
    expect(within(weight).getByText("−2.9 lb")).toBeInTheDocument();
    const calories = screen.getByRole("region", { name: "Calories" });
    expect(within(calories).getByText("2,200")).toBeInTheDocument();
    expect(within(calories).getByText(/daily avg, 6 wks/)).toBeInTheDocument();
    expect(within(calories).getAllByTestId("ft-bar")).toHaveLength(38);
    expect(screen.getByText("90 g")).toBeInTheDocument();
    expect(screen.getByText("38 of 42")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "6W" })).toHaveAttribute("aria-pressed", "true");
    expect(document.querySelector(".ft-bar-today")).not.toBeNull();
  });

  it("reads another span and draws a year as weekly bars", async () => {
    const read = vi.spyOn(api, "foodTrends").mockImplementation(async (days) => trends(days));
    render(<TrendsView onBack={() => {}} />);
    await screen.findByRole("region", { name: "Weight" });
    fireEvent.click(screen.getByRole("button", { name: "1Y" }));
    await waitFor(() => expect(read).toHaveBeenLastCalledWith(365, expect.any(Number)));
    await waitFor(() => expect(screen.getAllByTestId("ft-bar")).toHaveLength(53));
    expect(screen.getByText("Each week's average")).toBeInTheDocument();
    expect(screen.queryByText("Today so far is faded")).toBeNull();
  });

  it("says when the span has nothing in it", async () => {
    const empty = trends(7);
    vi.spyOn(api, "foodTrends").mockResolvedValue({
      ...empty,
      days: empty.days.map((d) => ({ ...d, kcal: null, meals: 0, protein_g: null })),
      weights: [],
      weight_avg7: [],
    });
    render(<TrendsView onBack={() => {}} />);
    expect(await screen.findByText("No weigh-ins in this span")).toBeInTheDocument();
    expect(screen.getByText("No meals estimated in this span")).toBeInTheDocument();
    expect(screen.getByText("0 of 7")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("says when the box won't answer, and tries again", async () => {
    const read = vi
      .spyOn(api, "foodTrends")
      .mockRejectedValueOnce(new ApiError(503, "trends unreachable"))
      .mockResolvedValueOnce(trends(42));
    render(<TrendsView onBack={() => {}} />);
    expect(
      await screen.findByText(/Couldn't load trends — trends unreachable/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("region", { name: "Weight" })).toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(2);
  });
});
