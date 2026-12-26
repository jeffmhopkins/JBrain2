import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { localDate } from "../food/format";
import { foodDay, item, lunch } from "../food/testMeals";
import type { Meal } from "../food/types";
import { FoodScreen, POLL_MS } from "./FoodScreen";

const at = (h: number, m: number) => new Date(new Date().setHours(h, m, 0, 0)).toISOString();

function breakfast(): Meal {
  return lunch({
    id: "m-breakfast",
    eaten_at: at(7, 40),
    meal_label: "breakfast",
    kcal: 610,
    protein_g: 42,
    items: [
      item({ id: "b1", name: "Steak", position: 0, kcal: 330 }),
      item({ id: "b2", name: "Eggs", position: 1, kcal: 200 }),
      item({ id: "b3", name: "Greens", position: 2, kcal: 80 }),
    ],
  });
}

function today() {
  return foodDay({
    date: localDate(),
    meals: [
      breakfast(),
      lunch({ id: "m-est", status: "estimating", items: [], kcal: null, protein_g: null }),
    ],
    weight: {
      id: "w1",
      note_id: "nw",
      measured_at: at(6, 55),
      value: 183.4,
      unit: "lb",
    },
    weight_avg7: 183.6,
    kcal_avg28: 2230,
    last_weight: { id: "w1", note_id: "nw", measured_at: at(6, 55), value: 183.4, unit: "lb" },
  });
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:meal");
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("FoodScreen", () => {
  it("renders Today from the day's read", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(today());
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-est", status: "estimating" }));
    render(<FoodScreen onClose={() => {}} />);

    expect(await screen.findAllByText("610")).toHaveLength(2);
    expect(day).toHaveBeenCalledWith(localDate(), expect.any(Number));
    expect(screen.getByText("Today")).toBeInTheDocument();
    expect(screen.getByText("Eaten today")).toBeInTheDocument();
    expect(screen.getByText("1 entry · 1 estimating · 4-week average 2,230")).toBeInTheDocument();
    expect(screen.getByText("183.4")).toBeInTheDocument();
    expect(screen.getByText("183.6")).toBeInTheDocument();
    expect(screen.getByText("Steak, eggs, greens")).toBeInTheDocument();
    expect(screen.getByText("42 g protein")).toBeInTheDocument();
    expect(screen.getByText("Breakfast · 7:40 AM")).toBeInTheDocument();
    expect(screen.getByText("Estimating…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next day" })).toBeDisabled();
  });

  it("says when there is no weigh-in and walks back a day", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    render(<FoodScreen onClose={() => {}} />);
    expect(await screen.findByText("No weigh-in yet")).toBeInTheDocument();
    expect(screen.getByText(/Nothing logged yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Previous day" }));
    await waitFor(() => expect(screen.getByText("Yesterday")).toBeInTheDocument());
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    expect(day).toHaveBeenLastCalledWith(localDate(yesterday), expect.any(Number));
  });

  it("opens the estimate sheet and a line's fix sheet", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [lunch()] }));
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    const sheet = screen.getByRole("dialog", { name: "Lunch · 12:29 PM" });
    expect(within(sheet).getByText("740")).toBeInTheDocument();
    expect(within(sheet).getByText("28 g")).toBeInTheDocument();
    expect(within(sheet).getByText(/Tap a line to fix it/)).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: /Almonds/ }));
    expect(screen.getByRole("dialog", { name: "Fix a line" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Lunch · 12:29 PM" })).toBeNull();
  });

  it("deletes a meal only on the second tap", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [lunch()] }));
    const del = vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    fireEvent.click(screen.getByRole("button", { name: "Delete meal" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("m-lunch"));
    await waitFor(() => expect(screen.queryByText("Sausage, sliced, almonds, grapes")).toBeNull());
  });

  it("shows a photo as Estimating at once, then fills it in from the poll", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    let answer: (m: Meal) => void = () => {};
    const create = vi.spyOn(api, "foodCreateMeal").mockReturnValue(
      new Promise<Meal>((r) => {
        answer = r;
      }),
    );
    const estimating = lunch({ id: "m-new", status: "estimating", items: [], kcal: null });
    const poll = vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);

    const photo = new File(["jpeg"], "plate.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByTestId("food-camera"), { target: { files: [photo] } });

    // The row and the sheet are there before the box has answered.
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("Saving…")).toBeInTheDocument();
    expect(screen.getByText("Estimating…")).toBeInTheDocument();
    expect(screen.getByText("0 entries · 1 estimating")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({ photo, tzOffsetMinutes: expect.any(Number) }),
    );

    await act(async () => answer(estimating));
    expect(within(screen.getByRole("dialog")).getByText("Saved")).toBeInTheDocument();

    await waitFor(() => expect(poll).toHaveBeenCalledWith("m-new"), { timeout: POLL_MS + 1500 });
    await waitFor(() =>
      expect(within(screen.getByRole("dialog")).getByText("740")).toBeInTheDocument(),
    );
    expect(screen.getByText("1 entry")).toBeInTheDocument();
  });

  it("keeps an unsaved photo and sends it again on Try again", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(lunch({ id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    expect(await screen.findByText("Not saved")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByText("Saved")).toBeInTheDocument());
    const [first, second] = create.mock.calls.map((c) => c[0].clientId);
    expect(second).toBe(first);
  });

  it("logs a weigh-in and reads the day again", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(today());
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-est", status: "estimating" }));
    const log = vi.spyOn(api, "foodLogWeight").mockResolvedValue({
      id: "w2",
      note_id: "n2",
      measured_at: new Date().toISOString(),
      value: 183.6,
      unit: "lb",
    });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Weight$/ }));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    await waitFor(() =>
      expect(log).toHaveBeenCalledWith(expect.objectContaining({ value: 183.6, unit: "lb" })),
    );
    await waitFor(() => expect(day).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
