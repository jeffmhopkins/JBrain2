import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { FixLineSheet } from "./FixLineSheet";
import { lunch } from "./testMeals";

afterEach(() => vi.restoreAllMocks());

function open() {
  const meal = lunch();
  const almonds = meal.items[1] as (typeof meal.items)[number];
  const onDone = vi.fn();
  const onClose = vi.fn();
  render(<FixLineSheet meal={meal} item={almonds} onClose={onClose} onDone={onDone} />);
  return { meal, almonds, onDone, onClose };
}

describe("FixLineSheet", () => {
  it("says which food table row the estimate based the line on", () => {
    const meal = lunch();
    const first = meal.items[0] as (typeof meal.items)[number];
    const based = { ...first, ref_source: "usda" as const, ref_name: "Egg, whole, scrambled" };
    render(<FixLineSheet meal={meal} item={based} onClose={vi.fn()} onDone={vi.fn()} />);
    expect(screen.getByText("Based on USDA: Egg, whole, scrambled")).toBeInTheDocument();
  });

  it("says nothing of a basis for a line estimated without one", () => {
    open();
    expect(screen.queryByText(/Based on/)).not.toBeInTheDocument();
  });

  it("previews the line and the meal as the grams change", () => {
    open();
    expect(screen.getByTestId("fix-grams")).toHaveTextContent("35 g");
    expect(screen.getByTestId("fix-kcal")).toHaveTextContent("205");
    fireEvent.click(screen.getByRole("button", { name: "Less" }));
    fireEvent.click(screen.getByRole("button", { name: "Less" }));
    expect(screen.getByTestId("fix-grams")).toHaveTextContent("25 g");
    expect(screen.getByTestId("fix-kcal")).toHaveTextContent("146");
    expect(screen.getByRole("button", { name: /Save · meal now 681 kcal/ })).toBeInTheDocument();
    expect(screen.getByText("was ~35 g")).toBeInTheDocument();
  });

  it("steps by 1 g once the portion is under 20 g", () => {
    open();
    const less = screen.getByRole("button", { name: "Less" });
    for (let i = 0; i < 3; i++) fireEvent.click(less);
    expect(screen.getByTestId("fix-grams")).toHaveTextContent("20 g");
    fireEvent.click(less);
    expect(screen.getByTestId("fix-grams")).toHaveTextContent("19 g");
  });

  it("saves the grams, a new name and Remember as one fix", async () => {
    const { onDone } = open();
    const fixed = lunch({ kcal: 681 });
    const patch = vi.spyOn(api, "foodPatchItem").mockResolvedValue(fixed);
    fireEvent.click(screen.getByRole("button", { name: "Less" }));
    fireEvent.click(screen.getByRole("button", { name: "Less" }));
    fireEvent.change(screen.getByRole("textbox", { name: "What it is" }), {
      target: { value: "20 almonds" },
    });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(fixed));
    expect(patch).toHaveBeenCalledWith("i-almonds", {
      grams: 25,
      name: "20 almonds",
      remember: true,
    });
  });

  it("removes the line", async () => {
    const { onDone } = open();
    const left = lunch();
    const del = vi.spyOn(api, "foodDeleteItem").mockResolvedValue(left);
    fireEvent.click(screen.getByRole("button", { name: "Remove line" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(left));
    expect(del).toHaveBeenCalledWith("i-almonds");
  });
});
