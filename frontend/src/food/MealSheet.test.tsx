import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { MealSheet } from "./MealSheet";
import { kcalText } from "./format";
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
  // jsdom has no object URLs: the picked picture's preview needs one.
  URL.createObjectURL = vi.fn(() => "blob:after");
  URL.revokeObjectURL = vi.fn();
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
    const send = vi.fn(async (_f: File, _note?: string) => {});
    afterSheet(lunch(), null, { onAfterPhoto: send });
    expect(screen.getByRole("button", { name: "Didn't finish? Add an after photo" })).toBeVisible();
    const file = new File(["x"], "after.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByTestId("food-after-input"), { target: { files: [file] } });
    // Held until Send, so words can go with it; none said is none sent.
    expect(screen.getByRole("textbox", { name: "What you ate or left" })).toBeVisible();
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith(file, undefined));
  });

  it("sends what was said with the after photo, and shows it after", async () => {
    const send = vi.fn(async (_f: File, _note?: string) => {});
    afterSheet(lunch(), null, { onAfterPhoto: send });
    const file = new File(["x"], "after.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByTestId("food-after-input"), { target: { files: [file] } });
    fireEvent.change(screen.getByRole("textbox", { name: "What you ate or left" }), {
      target: { value: "  left the crusts " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith(file, "left the crusts"));
    cleanup();
    afterSheet(
      lunch({
        after_photo_attachment_id: "att-after",
        leftovers_status: "ready",
        after_note: "left the crusts",
      }),
      "/after.jpg",
    );
    expect(screen.getByText('"left the crusts"')).toBeInTheDocument();
  });

  it("drops a picked after photo on Cancel", () => {
    const send = vi.fn(async (_f: File, _note?: string) => {});
    afterSheet(lunch(), null, { onAfterPhoto: send });
    const file = new File(["x"], "after.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByTestId("food-after-input"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Didn't finish? Add an after photo" })).toBeVisible();
    expect(send).not.toHaveBeenCalled();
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

describe("MealSheet's correction in words (F9b)", () => {
  function adjustSheet(meal: Meal, onAdjust = vi.fn(async (_t: string) => {}), stale = false) {
    render(
      <MealSheet
        meal={meal}
        photo="/before.jpg"
        saving={false}
        unsaved={false}
        stale={stale}
        refusal={null}
        onClose={() => {}}
        onFix={() => {}}
        onRetry={async () => {}}
        onDelete={async () => {}}
        onAfterPhoto={async () => {}}
        onAdjust={onAdjust}
      />,
    );
    return onAdjust;
  }

  it("sends the correction typed and closes the box", async () => {
    const send = adjustSheet(lunch());
    fireEvent.click(screen.getByRole("button", { name: "Something different? Tell JBrain" }));
    const box = screen.getByRole("textbox", { name: "What to change" });
    expect(box).toHaveAttribute("placeholder", "e.g. I used ground turkey instead of beef");
    const go = screen.getByRole("button", { name: "Count it again" });
    expect(go).toBeDisabled();
    fireEvent.change(box, { target: { value: " turkey, not beef " } });
    fireEvent.click(go);
    await waitFor(() => expect(send).toHaveBeenCalledWith("turkey, not beef"));
    await waitFor(() =>
      expect(screen.queryByRole("textbox", { name: "What to change" })).toBeNull(),
    );
  });

  it("opens the same box to say what was eaten without a photo", () => {
    adjustSheet(lunch());
    fireEvent.click(screen.getByRole("button", { name: "Or just say what you ate" }));
    expect(screen.getByRole("textbox", { name: "What to change" })).toHaveAttribute(
      "placeholder",
      "e.g. I only ate about half the noodles",
    );
  });

  it("says what it is adjusting for, and offers no second box meanwhile", () => {
    adjustSheet(lunch({ adjust_status: "estimating", adjust_text: "turkey" }));
    expect(screen.getByText('Adjusting for "turkey"…')).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Something different? Tell JBrain" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Or just say what you ate" })).toBeNull();
  });

  it("says what changed once it lands", () => {
    adjustSheet(
      lunch({ adjust_status: "ready", adjust_text: "turkey", adjust_note: "About 90 kcal less." }),
    );
    expect(screen.getByText('You said "turkey". About 90 kcal less.')).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Something different? Tell JBrain" })).toBeVisible();
  });

  it("sends the same words again on Try again after a failure or a stall", async () => {
    const send = adjustSheet(lunch({ adjust_status: "failed", adjust_text: "turkey" }));
    expect(screen.getByText(/Couldn't make that change \("turkey"\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("turkey"));
    cleanup();
    const again = adjustSheet(
      lunch({ adjust_status: "estimating", adjust_text: "turkey" }),
      undefined,
      true,
    );
    expect(screen.getByText("This is taking longer than usual.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(again).toHaveBeenCalledWith("turkey"));
  });

  it("offers no correction before the meal is counted", () => {
    adjustSheet(lunch({ status: "estimating", items: [], approved_at: null }));
    expect(screen.queryByRole("button", { name: "Something different? Tell JBrain" })).toBeNull();
  });
});

describe("MealSheet's suggested change (F9c)", () => {
  const waiting = (over: Partial<Meal> = {}) => {
    const meal = lunch();
    return lunch({
      adjust_status: "proposed",
      adjust_text: "turkey, not beef",
      adjust_note: "Swapped the beef for turkey.",
      adjust_proposal: {
        items: [
          {
            name: "stroganoff with turkey",
            grams: 400,
            kcal: (meal.kcal ?? 0) - 90,
            protein_g: (meal.protein_g ?? 0) + 4,
            carbs_g: meal.carbs_g ?? 0,
            fat_g: (meal.fat_g ?? 0) - 11,
            change: "changed",
          },
        ],
        removed: ["milk"],
        kcal: (meal.kcal ?? 0) - 90,
        protein_g: (meal.protein_g ?? 0) + 4,
        carbs_g: meal.carbs_g ?? 0,
        fat_g: (meal.fat_g ?? 0) - 11,
      },
      ...over,
    });
  };

  function proposalSheet(meal: Meal) {
    const approve = vi.fn(async () => {});
    const dismiss = vi.fn(async () => {});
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
        onAfterPhoto={async () => {}}
        onAdjust={async () => {}}
        onApproveAdjust={approve}
        onDismissAdjust={dismiss}
      />,
    );
    return { approve, dismiss };
  }

  it("shows the suggested lines and how the totals move, changing nothing yet", () => {
    proposalSheet(waiting());
    const card = screen.getByRole("region", { name: "Suggested change" });
    expect(card).toHaveTextContent('For "turkey, not beef", JBrain suggests: Swapped the beef');
    expect(card).toHaveTextContent("stroganoff with turkey");
    expect(card).toHaveTextContent("changed");
    expect(card).toHaveTextContent("milk");
    expect(card).toHaveTextContent("removed");
    expect(card).toHaveTextContent("−90 kcal");
    expect(card).toHaveTextContent("protein +4 g");
    expect(card).toHaveTextContent("carbs no change");
    expect(card).toHaveTextContent("fat −11 g");
    // No second correction or "just say it" while one waits.
    expect(screen.queryByRole("button", { name: "Something different? Tell JBrain" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Or just say what you ate" })).toBeNull();
  });

  it("applies it on Approve and drops it on Dismiss", async () => {
    const { approve, dismiss } = proposalSheet(waiting());
    fireEvent.click(screen.getByRole("button", { name: "Approve change" }));
    await waitFor(() => expect(approve).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(dismiss).toHaveBeenCalled());
  });
});

describe("MealSheet's whole meal portion (F9d)", () => {
  function portionSheet(meal: Meal) {
    const save = vi.fn(async (_p: number) => {});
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
        onPortion={save}
      />,
    );
    return save;
  }

  it("scales everything shown live and saves only on Save", async () => {
    const meal = lunch();
    const save = portionSheet(meal);
    expect(screen.getByText("1×")).toBeInTheDocument();
    const before = screen.getByText("kcal").parentElement?.textContent;
    fireEvent.click(screen.getByRole("button", { name: "Bigger portion" }));
    fireEvent.click(screen.getByRole("button", { name: "Bigger portion" }));
    expect(screen.getByText("1.5×")).toBeInTheDocument();
    const kcal = Math.round((meal.kcal ?? 0) * 1.5).toLocaleString("en-US");
    expect(screen.getByText("kcal").parentElement).toHaveTextContent(kcal);
    expect(screen.getByText("kcal").parentElement?.textContent).not.toBe(before);
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Save portion" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(1.5));
  });

  it("puts a chosen portion back on Cancel, and a saved one back to 1×", async () => {
    portionSheet(lunch());
    fireEvent.click(screen.getByRole("button", { name: "Smaller portion" }));
    expect(screen.getByText("¾×")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("1×")).toBeInTheDocument();
    cleanup();
    const save = portionSheet(lunch({ portion: 1.5 }));
    fireEvent.click(screen.getByRole("button", { name: "Back to 1×" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(1));
  });

  it("drops an unsaved portion's preview once the control hides", () => {
    const meal = lunch();
    const props = {
      photo: null,
      saving: false,
      unsaved: false,
      stale: false,
      refusal: null,
      onClose: () => {},
      onFix: () => {},
      onRetry: async () => {},
      onDelete: async () => {},
      onPortion: async () => {},
    };
    const { rerender } = render(<MealSheet meal={meal} {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Bigger portion" }));
    const whole = kcalText(meal.kcal);
    expect(screen.getByText("kcal").parentElement).not.toHaveTextContent(whole);
    rerender(
      <MealSheet meal={{ ...meal, adjust_status: "estimating", adjust_text: "x" }} {...props} />,
    );
    expect(screen.getByText("kcal").parentElement).toHaveTextContent(whole);
  });

  it("holds still while a correction waits or the count is running", () => {
    portionSheet(lunch({ adjust_status: "estimating", adjust_text: "x" }));
    expect(screen.queryByRole("group", { name: "Whole meal portion" })).toBeNull();
    cleanup();
    portionSheet(lunch({ status: "estimating", items: [], approved_at: null }));
    expect(screen.queryByRole("group", { name: "Whole meal portion" })).toBeNull();
  });
});
