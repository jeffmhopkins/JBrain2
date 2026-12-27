import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MealSheet } from "./MealSheet";
import { lunch } from "./testMeals";
import type { Meal } from "./types";

function show(meal: Meal) {
  return render(
    <MealSheet
      meal={meal}
      photo={null}
      saving={false}
      unsaved={false}
      stale={false}
      refusal={null}
      onClose={vi.fn()}
      onFix={vi.fn()}
      onRetry={vi.fn()}
      onDelete={vi.fn()}
    />,
  );
}

const SAID = "Two eggs, scrambled.\n\n› Looked up “scrambled eggs” in the food tables: 3 matches\n";

describe("MealSheet's account of the estimate (F8b)", () => {
  it("streams it open while the box works the meal out", () => {
    show(lunch({ status: "estimating", items: [], kcal: null, analysis: SAID }));
    const details = screen.getByText("Working it out…").closest("details");
    expect(details).toHaveAttribute("open");
    expect(details).toHaveTextContent("Looked up “scrambled eggs”");
    expect(screen.getByText(/the lines land here when it's done/)).toBeInTheDocument();
  });

  it("keeps it folded under the lines once the meal is counted", () => {
    show(lunch({ analysis: SAID }));
    const details = screen.getByText("How this was worked out").closest("details");
    expect(details).not.toHaveAttribute("open");
    expect(details).toHaveTextContent("Two eggs, scrambled.");
  });

  it("shows nothing for a meal counted before there was an account", () => {
    show(lunch());
    expect(screen.queryByText("How this was worked out")).not.toBeInTheDocument();
  });
});
