import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { TrendsView } from "./TrendsView";
import { localDate, shiftDate } from "./format";
import type { BurnedSync } from "./healthConnect";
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
      burned_kcal: null,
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

const SYNC: BurnedSync = {
  state: "none",
  connect: async () => {},
  dismiss: () => {},
  refused: false,
  more: "none",
  allowMore: async () => {},
  dismissMore: () => {},
  moreRefused: false,
  held: [],
  checkAgain: () => {},
  rereadYear: async () => {},
  yearSaved: null,
};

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

  it("draws calories burned as a line over the bars, and clears it behind a second tap", async () => {
    const t = trends(42);
    const today = t.days.at(-1)?.date;
    const withBurned = {
      ...t,
      days: t.days.map((d) => ({ ...d, burned_kcal: d.date === today ? 900 : 2500 })),
    };
    const read = vi.spyOn(api, "foodTrends").mockResolvedValueOnce(withBurned).mockResolvedValue(t);
    const clear = vi.spyOn(api, "foodClearBurned").mockResolvedValue();
    render(<TrendsView onBack={() => {}} />);
    const calories = await screen.findByRole("region", { name: "Calories" });
    // Today's running total is left out of the average.
    expect(within(calories).getByText("Burned 2,500 kcal · daily avg")).toBeInTheDocument();
    expect(within(calories).getByText("Burned · Health Connect")).toBeInTheDocument();
    const line = within(calories).getByTestId("ft-burned").getAttribute("d") ?? "";
    expect(line.match(/[ML]/g)).toHaveLength(41);
    const button = screen.getByRole("button", { name: "Clear calories burned" });
    fireEvent.click(button);
    expect(clear).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(clear).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId("ft-burned")).toBeNull());
    expect(screen.queryByRole("button", { name: "Clear calories burned" })).toBeNull();
  });

  it("reads the past year again from Health Connect and says what came back", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends(42));
    const rereadYear = vi.fn(async () => {});
    const health = { ...SYNC, state: "on" as const, held: ["sleep" as const], rereadYear };
    const { rerender } = render(<TrendsView onBack={() => {}} health={health} />);
    fireEvent.click(await screen.findByRole("button", { name: "Read the past year again" }));
    expect(rereadYear).toHaveBeenCalledTimes(1);
    rerender(<TrendsView onBack={() => {}} health={{ ...health, yearSaved: 0 }} />);
    expect(await screen.findByText("Health Connect had nothing older to add.")).toBeInTheDocument();
    rerender(<TrendsView onBack={() => {}} health={{ ...SYNC, state: "on" as const }} />);
    expect(screen.queryByRole("button", { name: "Read the past year again" })).toBeNull();
  });

  it("keeps Allow more health data while some types are not allowed, with the hint after a no", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends(42));
    const allowMore = vi.fn(async () => {});
    const health = { ...SYNC, state: "on" as const, more: "off" as const, allowMore };
    const { rerender } = render(<TrendsView onBack={() => {}} health={health} />);
    fireEvent.click(await screen.findByRole("button", { name: "Allow more health data" }));
    expect(allowMore).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/App permissions → JBrain/)).toBeNull();
    rerender(<TrendsView onBack={() => {}} health={{ ...health, moreRefused: true }} />);
    expect(screen.getByText(/Health Connect → App permissions → JBrain/)).toBeInTheDocument();
    rerender(<TrendsView onBack={() => {}} health={{ ...health, more: "none" }} />);
    expect(screen.queryByRole("button", { name: "Allow more health data" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Connect Health Connect" })).toBeNull();
  });

  it("offers Connect Health Connect again once Today's prompt was put away", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends(42));
    const connect = vi.fn(async () => {});
    const health = { ...SYNC, state: "off" as const, connect, refused: true };
    const { rerender } = render(<TrendsView onBack={() => {}} health={health} />);
    fireEvent.click(await screen.findByRole("button", { name: "Connect Health Connect" }));
    expect(connect).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Health Connect → App permissions → JBrain/)).toBeInTheDocument();
    rerender(<TrendsView onBack={() => {}} health={{ ...health, state: "on" }} />);
    expect(screen.queryByRole("button", { name: "Connect Health Connect" })).toBeNull();
  });

  it("reads the span again after a sync and when Health Connect turns on", async () => {
    const read = vi.spyOn(api, "foodTrends").mockResolvedValue(trends(42));
    const off = { ...SYNC, state: "off" as const };
    const { rerender } = render(<TrendsView onBack={() => {}} health={off} refresh={0} />);
    await screen.findByRole("region", { name: "Weight" });
    expect(read).toHaveBeenCalledTimes(1);
    rerender(<TrendsView onBack={() => {}} health={{ ...off, state: "on" }} refresh={0} />);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    rerender(<TrendsView onBack={() => {}} health={{ ...off, state: "on" }} refresh={1} />);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(3));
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

  it("sets one day across both charts from a tap on either, and reads it out", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends(42));
    render(<TrendsView onBack={() => {}} />);
    const chart = await screen.findByRole("img", { name: /^Calories/ });
    expect(screen.getByText("Tap a chart to read one day")).toBeInTheDocument();
    // jsdom lays nothing out, so the chart is given the box a phone would.
    chart.getBoundingClientRect = () => ({ left: 0, width: 320 }) as DOMRect;
    fireEvent.pointerDown(chart, { clientX: 319 });
    const readout = await screen.findByRole("status");
    expect(readout).toHaveTextContent("Today");
    expect(readout).toHaveTextContent("Eaten 2,200");
    expect(readout).toHaveTextContent("Weight 183.4 lb");
    expect(screen.getAllByTestId("ft-cursor")).toHaveLength(2);

    fireEvent.pointerDown(chart, { clientX: 0 });
    expect(screen.getByRole("status")).toHaveTextContent("Weight 186.8 lb");
  });
});
