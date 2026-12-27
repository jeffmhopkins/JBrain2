import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { Meal } from "../food/types";
import { mealHeading } from "./MealCard";
import { SHARE_WITHHELD_VIEWS } from "./shareMode";
import type { ViewPayload } from "./types";
import { ToolView } from "./views/registry";

const view = (data: Record<string, unknown>): ViewPayload =>
  ({ view: "meal_card", surface: "inline", refs: [], data }) as unknown as ViewPayload;

const CARD = {
  meal_id: "m1",
  status: "ready",
  approved: false,
  logged_now: false,
  meal_label: "Breakfast",
  kcal: 180,
  items: [{ id: "i1", name: "fried eggs", grams: 100, kcal: 180 }],
};

function meal(over: Partial<Meal> = {}): Meal {
  return {
    id: "m1",
    note_id: "n1",
    eaten_at: "2026-12-27T14:00:00Z",
    meal_label: "Breakfast",
    note_text: null,
    status: "ready",
    photo_attachment_id: null,
    kcal: 180,
    protein_g: 12,
    carbs_g: 1,
    fat_g: 14,
    items: [
      {
        id: "i1",
        position: 0,
        name: "fried eggs",
        grams: 100,
        kcal: 180,
        protein_g: 12,
        carbs_g: 1,
        fat_g: 14,
        source: "model",
      },
    ],
    approved_at: null,
    ...over,
  } as Meal;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("meal_card", () => {
  it("shows the lines and logs through the owner's approve route", async () => {
    vi.spyOn(api, "foodMeal").mockResolvedValue(meal());
    const approve = vi
      .spyOn(api, "foodApproveMeal")
      .mockResolvedValue(meal({ approved_at: "2026-12-27T14:01:00Z" }));
    render(<ToolView payload={view(CARD)} />);
    expect(screen.getByText("fried eggs")).toBeInTheDocument();
    expect(screen.getByText("Needs review")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Approve and log" }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith("m1"));
    expect(await screen.findByText("Logged")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve and log" })).toBeNull();
  });

  it("discards on a second tap through the owner's delete route", async () => {
    vi.spyOn(api, "foodMeal").mockResolvedValue(meal());
    const del = vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    render(<ToolView payload={view(CARD)} />);
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to discard" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("m1"));
    expect(await screen.findByText("Discarded")).toBeInTheDocument();
  });

  it("waits while counting, and offers Undo for a favourite logged at once", async () => {
    vi.spyOn(api, "foodMeal").mockResolvedValue(meal({ status: "estimating", items: [] }));
    render(<ToolView payload={view({ ...CARD, status: "estimating", items: [] })} />);
    expect(screen.getByText("Counting calories…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve and log" })).toBeDisabled();
    cleanup();
    const del = vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    const now = new Date().toISOString();
    vi.spyOn(api, "foodMeal").mockResolvedValue(meal({ approved_at: now, eaten_at: now }));
    render(
      <ToolView payload={view({ ...CARD, approved: true, logged_now: true, eaten_at: now })} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("m1"));
    expect(await screen.findByText("Undone")).toBeInTheDocument();
  });

  it("shows a meal discarded elsewhere as gone, and renders names as text", async () => {
    vi.spyOn(api, "foodMeal").mockRejectedValue(new ApiError(404, "meal not found"));
    const hostile = '<img src=x onerror="alert(1)">';
    const { container } = render(
      <ToolView
        payload={view({ ...CARD, items: [{ id: "i1", name: hostile, grams: 1, kcal: 1 }] })}
      />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(await screen.findByText("Discarded")).toBeInTheDocument();
    expect(SHARE_WITHHELD_VIEWS.has("meal_card")).toBe(true);
  });

  it("offers no Undo for an older day's favourite, and logs a filled-in failed count", async () => {
    const old = "2020-01-01T08:00:00Z";
    vi.spyOn(api, "foodMeal").mockResolvedValue(meal({ approved_at: old, eaten_at: old }));
    render(
      <ToolView payload={view({ ...CARD, approved: true, logged_now: true, eaten_at: old })} />,
    );
    await screen.findByText("Logged");
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    cleanup();
    vi.spyOn(api, "foodMeal").mockResolvedValue(meal({ status: "failed" }));
    render(<ToolView payload={view({ ...CARD, status: "failed" })} />);
    expect(await screen.findByText("fried eggs")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve and log" })).toBeEnabled();
  });

  it("stops polling once the meal is gone", async () => {
    vi.useFakeTimers();
    try {
      const read = vi.spyOn(api, "foodMeal").mockRejectedValue(new ApiError(404, "meal not found"));
      render(<ToolView payload={view({ ...CARD, status: "estimating", items: [] })} />);
      await vi.advanceTimersByTimeAsync(10);
      expect(screen.getByText("Discarded")).toBeInTheDocument();
      const calls = read.mock.calls.length;
      await vi.advanceTimersByTimeAsync(20_000);
      expect(read.mock.calls.length).toBe(calls);
    } finally {
      vi.useRealTimers();
    }
  });

  it("heads the card with the slot and its time, and protein under it as on Today", async () => {
    const noon = new Date(2026, 11, 27, 12, 0).toISOString();
    expect(mealHeading("lunch", noon)).toBe("Lunch · 12p");
    expect(mealHeading("breakfast", new Date(2026, 11, 27, 8, 5).toISOString())).toBe(
      "Breakfast · 8:05a",
    );
    expect(mealHeading("lunch", "")).toBe("Lunch");
    vi.spyOn(api, "foodMeal").mockResolvedValue(
      meal({ meal_label: "lunch", eaten_at: noon, protein_g: 41.6 }),
    );
    render(
      <ToolView
        payload={view({
          ...CARD,
          meal_label: "lunch",
          eaten_at: noon,
          kcal: 1800,
          protein_g: 41.6,
        })}
      />,
    );
    expect(screen.getByText("Lunch · 12p")).toBeInTheDocument();
    expect(screen.getByText("42 g protein")).toBeInTheDocument();
    expect(screen.getByText("1,800 kcal")).toBeInTheDocument();
  });

  it("puts Discard and Approve and log on one row, the yes last, and no protein before a count", () => {
    vi.spyOn(api, "foodMeal").mockReturnValue(new Promise(() => {}));
    const { container } = render(
      <ToolView payload={view({ ...CARD, status: "estimating", items: [], protein_g: 0 })} />,
    );
    const row = container.querySelector(".meal-acts");
    expect([...(row?.querySelectorAll("button") ?? [])].map((b) => b.textContent)).toEqual([
      "Discard",
      "Approve and log",
    ]);
    expect(screen.queryByText(/g protein/)).toBeNull();
    cleanup();
    // A card saved before protein rode the payload shows none rather than a zero.
    render(<ToolView payload={view(CARD)} />);
    expect(screen.queryByText(/g protein/)).toBeNull();
  });
});
