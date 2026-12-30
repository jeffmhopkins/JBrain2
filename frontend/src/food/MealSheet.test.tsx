import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { MealSheet } from "./MealSheet";
import { item, lunch } from "./testMeals";
import type { Meal, MealLiveEvent } from "./types";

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

function liveFeed(...events: MealLiveEvent[]) {
  return vi.spyOn(api, "foodMealLive").mockImplementation(async function* () {
    for (const e of events) yield e;
  });
}

describe("MealSheet's account of the estimate (F8b)", () => {
  it("streams it open while the box works the meal out", () => {
    liveFeed({ type: "unavailable" });
    show(lunch({ status: "estimating", items: [], kcal: null, analysis: SAID }));
    const details = screen.getByText("Working it out…").closest("details");
    expect(details).toHaveAttribute("open");
    expect(details).toHaveTextContent("Looked up “scrambled eggs”");
    expect(screen.getByText(/the lines land here when it's done/)).toBeInTheDocument();
  });

  it("follows the live stream ahead of the stored account", async () => {
    const feed = liveFeed(
      { type: "snapshot", run: 1, text: "Two eggs" },
      { type: "delta", run: 1, offset: 8, text: ", scrambled, on toast" },
    );
    show(lunch({ id: "m-live", status: "estimating", items: [], kcal: null, analysis: "Two" }));
    await waitFor(() =>
      expect(screen.getByText("Working it out…").closest("details")).toHaveTextContent(
        "Two eggs, scrambled, on toast",
      ),
    );
    expect(feed).toHaveBeenCalledWith("m-live", expect.any(AbortSignal));
  });

  it("opens no stream for a meal that is already counted", () => {
    const feed = liveFeed();
    show(lunch({ analysis: SAID }));
    expect(feed).not.toHaveBeenCalled();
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

describe("MealSheet header and favorite", () => {
  function open(meal: Meal, extra: Record<string, unknown> = {}) {
    const onFavourite = vi.fn();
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
        onFavourite={onFavourite}
        {...extra}
      />,
    );
    return onFavourite;
  }

  it("shows the row's food icon where a meal has no photo", () => {
    const coffee = lunch({
      photo_attachment_id: null,
      items: [item({ id: "c", name: "black coffee", kcal: 5 })],
    });
    open(coffee);
    expect(document.querySelector(".food-est-icon")).toHaveAttribute("data-food-icon", "coffee");
  });

  it("shows the photo, not the icon, where the meal has one", () => {
    open(lunch(), { photo: "blob:plate" });
    expect(screen.getByRole("img", { name: "The meal" })).toHaveAttribute("src", "blob:plate");
    expect(document.querySelector(".food-est-icon")).toBeNull();
  });

  it("names the favorite a meal is, with the star filled, instead of offering one", () => {
    open(lunch(), { favourite: { name: "Picnic lunch", from: true } });
    expect(screen.getByText("Picnic lunch").closest("p")).toHaveTextContent(
      "From your favorite: Picnic lunch",
    );
    expect(screen.queryByRole("button", { name: /Make a favorite/ })).toBeNull();
  });

  it("says a meal only matching a favorite matches it", () => {
    open(lunch(), { favourite: { name: "Picnic lunch", from: false } });
    expect(screen.getByText("Picnic lunch").closest("p")).toHaveTextContent(
      "Matches your favorite: Picnic lunch",
    );
    expect(screen.queryByRole("button", { name: /Make a favorite/ })).toBeNull();
  });

  it("offers Make a favorite for a logged meal that isn't one", () => {
    const onFavourite = open(lunch());
    fireEvent.click(screen.getByRole("button", { name: /Make a favorite/ }));
    expect(onFavourite).toHaveBeenCalled();
    expect(screen.queryByText(/From your favorite/)).toBeNull();
  });
});

describe("MealSheet's after photo (F9)", () => {
  function afterSheet(
    meal: Meal,
    after: string | null,
    handlers: {
      onAfterPhoto?: (f: File) => Promise<void>;
      onRemoveAfter?: () => Promise<void>;
      onRetryLeftovers?: () => Promise<void>;
    } = {},
  ) {
    render(
      <MealSheet
        meal={meal}
        photo="/before.jpg"
        saving={false}
        unsaved={false}
        stale={false}
        refusal={null}
        onClose={() => {}}
        onFix={() => {}}
        onRetry={async () => {}}
        onDelete={async () => {}}
        after={after}
        onAfterPhoto={handlers.onAfterPhoto ?? (async () => {})}
        onRemoveAfter={handlers.onRemoveAfter}
        onRetryLeftovers={handlers.onRetryLeftovers}
      />,
    );
  }

  it("offers an after photo on a counted meal and sends the picture taken", async () => {
    const send = vi.fn(async (_f: File) => {});
    afterSheet(lunch(), null, { onAfterPhoto: send });
    expect(screen.getByRole("button", { name: "Didn't finish? Add an after photo" })).toBeVisible();
    const file = new File(["x"], "after.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByTestId("food-after-input"), { target: { files: [file] } });
    await waitFor(() => expect(send).toHaveBeenCalledWith(file));
  });

  it("offers none while the meal is still being counted", () => {
    afterSheet(lunch({ status: "estimating", items: [], approved_at: null }), null);
    expect(screen.queryByRole("button", { name: /after photo/ })).toBeNull();
  });

  it("shows before and after while it works out what was left", () => {
    afterSheet(
      lunch({ after_photo_attachment_id: "att-after", leftovers_status: "estimating" }),
      "/after.jpg",
    );
    expect(screen.getByRole("img", { name: "The meal before" })).toHaveAttribute(
      "src",
      "/before.jpg",
    );
    expect(screen.getByRole("img", { name: "What was left" })).toHaveAttribute("src", "/after.jpg");
    expect(screen.getByText("Working out what was left…")).toBeInTheDocument();
  });

  it("says what was eaten of each line and of the plate as served", async () => {
    const base = lunch();
    const meal = lunch({
      after_photo_attachment_id: "att-after",
      leftovers_status: "ready",
      leftovers_note: "About half the sausage left.",
      kcal: 525,
      items: base.items.map((it, i) =>
        i === 0
          ? { ...it, grams: 65, kcal: 215, served_grams: 130, served_kcal: 430, left_share: 0.5 }
          : it,
      ),
    });
    const remove = vi.fn(async () => {});
    afterSheet(meal, "/after.jpg", { onRemoveAfter: remove });
    expect(screen.getByText("About half the sausage left.")).toBeInTheDocument();
    expect(screen.getByText(/50% eaten of 130 g/)).toBeInTheDocument();
    expect(screen.getByText("of 740 served")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalled());
  });

  it("offers Try again when working it out failed", async () => {
    const retry = vi.fn(async () => {});
    afterSheet(
      lunch({ after_photo_attachment_id: "att-after", leftovers_status: "failed" }),
      "/after.jpg",
      { onRetryLeftovers: retry },
    );
    expect(screen.getByText(/Couldn't work out what was left/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(retry).toHaveBeenCalled());
  });
});
