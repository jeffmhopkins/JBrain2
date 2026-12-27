import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MealSheet } from "./MealSheet";
import { lunch } from "./testMeals";
import type { Meal } from "./types";

afterEach(() => vi.restoreAllMocks());

const COFFEE = "One cup of coffee and a Nestlé hazelnut Cramer cup";

function sheet(meal: Meal, onRetext = vi.fn(async (_t: string) => {})) {
  render(
    <MealSheet
      meal={meal}
      photo={null}
      saving={false}
      unsaved={false}
      stale={false}
      refusal={null}
      onClose={() => {}}
      onFix={() => {}}
      onRetry={async () => {}}
      onDelete={async () => {}}
      onRetext={onRetext}
    />,
  );
  return onRetext;
}

describe("MealSheet description", () => {
  it("retypes the quoted words of a waiting meal and says it counts again", async () => {
    const save = sheet(lunch({ approved_at: null, note_text: COFFEE, photo_attachment_id: null }));
    fireEvent.click(screen.getByRole("button", { name: `Edit what you had: ${COFFEE}` }));
    const box = screen.getByRole("textbox", { name: "What you had" });
    expect(box).toHaveValue(COFFEE);
    expect(screen.getByText("Saving counts it again from these words.")).toBeInTheDocument();
    fireEvent.change(box, { target: { value: " One coffee and a hazelnut creamer cup " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("One coffee and a hazelnut creamer cup"));
    await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
  });

  it("offers no edit once the meal's note carries clarification answers", () => {
    sheet(lunch({ note_text: COFFEE, photo_attachment_id: null, note_editable: false }));
    expect(screen.queryByRole("button", { name: /Edit what you had/ })).toBeNull();
    expect(screen.getByText(`"${COFFEE}"`)).toBeInTheDocument();
  });

  it("keeps a logged meal's count, and a typed meal can't be left with no words", () => {
    sheet(lunch({ note_text: COFFEE, photo_attachment_id: null }));
    fireEvent.click(screen.getByRole("button", { name: `Edit what you had: ${COFFEE}` }));
    expect(screen.getByText(/The count stays as logged/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "  " } });
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.getByRole("button", { name: `Edit what you had: ${COFFEE}` }),
    ).toBeInTheDocument();
  });

  it("offers words for a photo-only meal", () => {
    sheet(lunch({ note_text: null }));
    fireEvent.click(screen.getByRole("button", { name: "Add what you had" }));
    expect(screen.getByRole("textbox", { name: "What you had" })).toHaveValue("");
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
  });
});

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
