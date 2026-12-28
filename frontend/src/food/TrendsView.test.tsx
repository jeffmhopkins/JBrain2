import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { between } from "./BandChart";
import { TrendsView } from "./TrendsView";
import { localDate, shiftDate } from "./format";
import type { BurnedSync } from "./healthConnect";
import type { FoodDay, FoodTrends } from "./types";

afterEach(() => vi.restoreAllMocks());

function trends(count = 365): FoodTrends {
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
  const at = (back: number) => `${shiftDate(today, -back)}T07:00:00`;
  return {
    days,
    weights: [
      { id: "w1", note_id: "n1", measured_at: at(80), value: 190.0, unit: "lb" },
      { id: "w2", note_id: "n2", measured_at: at(40), value: 187.0, unit: "lb" },
      { id: "w3", note_id: "n3", measured_at: at(3), value: 184.0, unit: "lb" },
      { id: "w4", note_id: "n4", measured_at: at(0), value: 183.0, unit: "lb" },
    ],
    weight_avg7: [],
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
};

/** jsdom lays nothing out, so a chart's touch surface gets the box a phone would. */
function touchSurface(region: HTMLElement): HTMLElement {
  const el = region.querySelector(".fb-touch") as HTMLElement;
  el.getBoundingClientRect = () => ({ left: 0, width: 340, top: 0, height: 170 }) as DOMRect;
  return el;
}

function tap(el: HTMLElement, clientX: number) {
  fireEvent.pointerDown(el, { clientX, pointerId: 1 });
  fireEvent.pointerUp(el, { clientX, pointerId: 1 });
}

describe("TrendsView", () => {
  it("reads the year once and opens on the last three months", async () => {
    const read = vi.spyOn(api, "foodTrends").mockResolvedValue(trends());
    render(<TrendsView onBack={() => {}} />);
    const weight = await screen.findByRole("region", { name: "Weight" });
    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledWith(365, expect.any(Number));
    // The last week's weigh-ins average 183.5; the first in view, 80 days back, was 190.
    expect(within(weight).getByText("183.5")).toBeInTheDocument();
    expect(within(weight).getByText("▼ 6.5 lb")).toBeInTheDocument();
    const calories = screen.getByRole("region", { name: "Calories" });
    expect(within(calories).getByText("2,200")).toBeInTheDocument();
    expect(within(calories).getByTestId("fb-avg").getAttribute("d")).toMatch(/^M/);
    expect(screen.getByRole("button", { name: "3M" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("90 g")).toBeInTheDocument();
    expect(screen.getByText(/of 91$/)).toBeInTheDocument();
  });

  it("eases the window to another span without reading again", async () => {
    const read = vi.spyOn(api, "foodTrends").mockResolvedValue(trends());
    render(<TrendsView onBack={() => {}} />);
    await screen.findByRole("region", { name: "Weight" });
    fireEvent.click(screen.getByRole("button", { name: "1W" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "1W" })).toHaveAttribute("aria-pressed", "true"),
    );
    expect(screen.getByText(/of 7$/)).toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("says when the view has nothing in it", async () => {
    const empty = trends(30);
    vi.spyOn(api, "foodTrends").mockResolvedValue({
      ...empty,
      days: empty.days.map((d) => ({ ...d, kcal: null, meals: 0, protein_g: null })),
      weights: [],
    });
    render(<TrendsView onBack={() => {}} />);
    expect(await screen.findByText("No weigh-ins in view")).toBeInTheDocument();
    expect(screen.getByText("No meals estimated in view")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByRole("region", { name: "Sleep" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Heart rate" })).toBeNull();
  });

  it("draws burned as a dashed line, leaves today's running total out, and clears it", async () => {
    const t = trends();
    const today = t.days.at(-1)?.date;
    const withBurned = {
      ...t,
      days: t.days.map((d) => ({ ...d, burned_kcal: d.date === today ? 900 : 2500 })),
    };
    const read = vi.spyOn(api, "foodTrends").mockResolvedValueOnce(withBurned).mockResolvedValue(t);
    const clear = vi.spyOn(api, "foodClearBurned").mockResolvedValue();
    render(<TrendsView onBack={() => {}} />);
    const calories = await screen.findByRole("region", { name: "Calories" });
    expect(within(calories).getByText(/vs 2,500 burned/)).toBeInTheDocument();
    expect(within(calories).getByText("−300/day")).toBeInTheDocument();
    expect(within(calories).getByTestId("fb-burned")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear calories burned" }));
    expect(clear).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(clear).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId("fb-burned")).toBeNull());
  });

  it("adds sleep and resting heart rate rows when the phone sent them", async () => {
    const t = trends();
    vi.spyOn(api, "foodTrends").mockResolvedValue({
      ...t,
      days: t.days.map((d, i) => ({
        ...d,
        asleep_min: 400 + (i % 3) * 30,
        resting_bpm: 55 + (i % 4),
      })),
    });
    render(<TrendsView onBack={() => {}} />);
    const sleep = await screen.findByRole("region", { name: "Sleep" });
    expect(within(sleep).getByText("6h 40m – 7h 40m")).toBeInTheDocument();
    const heart = screen.getByRole("region", { name: "Heart rate" });
    expect(within(heart).getByText("55 – 58 bpm")).toBeInTheDocument();
  });

  it("holds one day across every chart from a tap, and opens that night", async () => {
    const t = trends();
    const nightOf = t.days.at(-4)?.date as string;
    vi.spyOn(api, "foodTrends").mockResolvedValue({
      ...t,
      days: t.days.map((d) => ({ ...d, asleep_min: 420 })),
    });
    const day = vi.spyOn(api, "foodDay").mockResolvedValue({ sleep: null } as unknown as FoodDay);
    render(<TrendsView onBack={() => {}} />);
    const calories = await screen.findByRole("region", { name: "Calories" });
    // 286 px into a 298 px plot over the last 91 days: four days back, in a two-day bucket.
    tap(touchSurface(calories), 320);
    await waitFor(() => expect(screen.getAllByTestId("fb-cursor")).toHaveLength(3));
    expect(within(calories).getByRole("status")).toHaveTextContent("avg 2,200");
    fireEvent.click(screen.getByRole("button", { name: /See the night of/ }));
    await waitFor(() => expect(day).toHaveBeenCalledWith(nightOf, expect.any(Number)));
    expect(await screen.findByText("No sleep on record for this night")).toBeInTheDocument();
  });

  it("reads days from the keyboard, starting at today and letting go on Escape", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends());
    render(<TrendsView onBack={() => {}} />);
    const chart = await screen.findByRole("application", { name: /^Weight/ });
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    await waitFor(() => expect(screen.getAllByTestId("fb-cursor")).toHaveLength(2));
    expect(
      within(screen.getByRole("region", { name: "Weight" })).getByRole("status"),
    ).toHaveTextContent("183.0 lb");
    // Two days back sits in a two-day bucket with no weigh-in: nothing to read out.
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(within(screen.getByRole("region", { name: "Weight" })).queryByRole("status")).toBeNull();
    fireEvent.keyDown(chart, { key: "Escape" });
    await waitFor(() => expect(screen.queryAllByTestId("fb-cursor")).toHaveLength(0));
  });

  it("zoomed in past three days, draws heart rate by the minute on an axis of hours", async () => {
    const t = trends();
    // A fresh year each read, as the box sends.
    vi.spyOn(api, "foodTrends").mockImplementation(async () => ({
      ...t,
      days: t.days.map((d) => ({ ...d, resting_bpm: 60 })),
    }));
    const today = localDate();
    const minutes = vi.spyOn(api, "foodHeartDay").mockImplementation(async (date) => {
      const [y = 0, mo = 1, d = 1] = date.split("-").map(Number);
      return {
        date,
        resting_bpm: 60,
        min_bpm: 60,
        avg_bpm: 70,
        max_bpm: 130,
        // A minute a sample all day, 70 but for 130 at 23:00.
        samples: Array.from({ length: 1440 }, (_, m) => ({
          at: new Date(y, mo - 1, d, 0, m).toISOString(),
          bpm: m === 1380 ? 130 : 70,
        })),
      };
    });
    const { rerender } = render(<TrendsView onBack={() => {}} />);
    const heart = await screen.findByRole("region", { name: "Heart rate" });
    expect(minutes).not.toHaveBeenCalled();
    expect(within(heart).queryByTestId("fb-fine")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "1W" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "1W" })).toHaveAttribute("aria-pressed", "true"),
    );
    // Two double-taps at the right edge: a week, then three and a half days, then under two.
    const el = touchSurface(heart);
    for (let round = 0; round < 2; round++) {
      for (let k = 0; k < 2; k++) {
        fireEvent.pointerDown(el, { clientX: 330, pointerId: 1 });
        fireEvent.pointerUp(el, { clientX: 330, pointerId: 1 });
      }
      await new Promise((r) => setTimeout(r, 450));
    }
    await waitFor(() =>
      expect(minutes).toHaveBeenCalledWith(today, expect.any(Number), expect.any(Number)),
    );
    await waitFor(() => expect(within(heart).getAllByTestId("fb-fine").length).toBeGreaterThan(0));
    expect(within(heart).getByText("Heart rate · by the minute")).toBeInTheDocument();
    expect(screen.getByText(/hold to read a minute/)).toBeInTheDocument();
    // The axis reads hours now, not dates alone.
    expect(within(heart).getByRole("img", { name: "Heart rate by the minute" })).toHaveTextContent(
      /\d+[ap]/,
    );
    expect(within(heart).getByText("70 – 130 bpm")).toBeInTheDocument();

    // The keyboard reads a minute, and stepping past the right edge keeps the cursor in view.
    const chart = within(heart).getByRole("application");
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    await waitFor(() =>
      expect(within(heart).getByRole("status")).toHaveTextContent(/, \d+:\d\d [AP]M · \d+ bpm$/),
    );
    for (let k = 0; k < 6; k++) fireEvent.keyDown(chart, { key: "ArrowRight" });
    await waitFor(() => expect(within(heart).getByTestId("fb-cursor")).toBeInTheDocument());

    // A sync reads the year again, and today's minutes with it.
    const before = minutes.mock.calls.filter(([d]) => d === today).length;
    rerender(<TrendsView onBack={() => {}} refresh={1} />);
    await waitFor(() =>
      expect(minutes.mock.calls.filter(([d]) => d === today).length).toBeGreaterThan(before),
    );
  });

  it("finds the readings in a window by halving", () => {
    const pts = [0.1, 0.5, 1.2, 2.9, 3.0].map((x) => ({ x, v: x }));
    expect(between(pts, 0.5, 2.9).map((q) => q.x)).toEqual([0.5, 1.2, 2.9]);
    expect(between(pts, 4, 5)).toEqual([]);
    // Both edges hold at day indexes far past 1, where a float's epsilon is lost.
    const late = [300, 300.5, 301].map((x) => ({ x, v: x }));
    expect(between(late, 300, 301).map((q) => q.x)).toEqual([300, 300.5, 301]);
  });

  it("pans every chart together with one drag", async () => {
    vi.spyOn(api, "foodTrends").mockResolvedValue(trends());
    render(<TrendsView onBack={() => {}} />);
    const weight = await screen.findByRole("region", { name: "Weight" });
    const el = touchSurface(weight);
    fireEvent.pointerDown(el, { clientX: 200, pointerId: 1 });
    fireEvent.pointerMove(el, { clientX: 300, pointerId: 1 });
    await act(async () => {
      fireEvent.pointerUp(el, { clientX: 300, pointerId: 1 });
    });
    // Dragged right is back in time: the window no longer ends today, so no chip matches.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "3M" })).toHaveAttribute("aria-pressed", "false"),
    );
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

  it("reads the year again after a sync and when Health Connect turns on", async () => {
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
});
