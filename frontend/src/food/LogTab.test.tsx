import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { LogTab } from "./LogTab";
import { item, lunch } from "./testMeals";

afterEach(() => vi.restoreAllMocks());

describe("LogTab", () => {
  it("shows a meal's photo, or a food icon from its words when it has none", async () => {
    const date = new Date().toISOString().slice(0, 10);
    vi.spyOn(api, "foodLog").mockResolvedValue({
      days: [
        {
          date,
          meals: [
            lunch({ id: "pic" }),
            lunch({
              id: "nopic",
              photo_attachment_id: null,
              items: [item({ id: "n1", name: "Black coffee" })],
            }),
          ],
          weights: [],
          burned_kcal: null,
        },
      ],
      next_before: null,
    });
    render(<LogTab onOpenMeal={() => undefined} />);
    const coffee = (await screen.findByText("Black coffee")).closest("button") as HTMLElement;
    expect(coffee.querySelector("img")).toBeNull();
    expect(coffee.querySelector("[data-food-icon]")).toHaveAttribute("data-food-icon", "coffee");
    const rows = screen.getAllByRole("button").filter((b) => b.classList.contains("food-log-row"));
    const withPhoto = rows.find((r) => r !== coffee) as HTMLElement;
    expect(withPhoto.querySelector("img.food-log-ico")).not.toBeNull();
    expect(withPhoto.querySelector("[data-food-icon]")).toBeNull();
  });
});
