import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { localDate } from "../food/format";
import { foodDay, item, lunch } from "../food/testMeals";
import type { Favourite, FoodLog, Meal } from "../food/types";
import { DONE_MS, FoodScreen } from "./FoodScreen";

const coffee: Favourite = {
  id: "fav-coffee",
  name: "Morning coffee",
  kcal: 120,
  times_used: 4,
  last_used_at: null,
  items: [
    {
      position: 0,
      name: "Latte",
      grams: 300,
      kcal: 120,
      protein_g: 6,
      carbs_g: 9,
      fat_g: 6,
    },
  ],
};

function waiting(over: Partial<Meal> = {}): Meal {
  return lunch({ id: "m-wait", approved_at: null, ...over });
}

function emptyLog(over: Partial<FoodLog> = {}): FoodLog {
  return { days: [], next_before: null, ...over };
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:meal");
  URL.revokeObjectURL = vi.fn();
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  vi.spyOn(api, "foodFavourites").mockResolvedValue([]);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

/** The lit row of a meal just logged or changed, once it is on the card. */
async function lit(): Promise<HTMLElement> {
  let row: HTMLElement | null = null;
  await waitFor(() => {
    row = document.querySelector<HTMLElement>(".fm-done");
    expect(row).not.toBeNull();
  });
  return row as unknown as HTMLElement;
}

describe("FoodScreen F4: approve before log", () => {
  it("leaves a counted meal out of Eaten until it is approved, then logs it", async () => {
    const meal = waiting();
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({ date: localDate(), needs_review: [meal] }),
    );
    const approve = vi
      .spyOn(api, "foodApproveMeal")
      .mockResolvedValue({ ...meal, approved_at: new Date().toISOString() });
    render(<FoodScreen onClose={() => {}} />);

    expect(await screen.findByText("Needs review · tap to approve")).toBeInTheDocument();
    expect(screen.getByText("0 entries · 1 to review")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Sausage, sliced, almonds, grapes"));
    const sheet = screen.getByRole("dialog");
    expect(within(sheet).getByText("Needs review")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: "Approve and log" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(approve).toHaveBeenCalledWith("m-wait");
    expect(screen.getByText("1 entry · 740 kcal")).toBeInTheDocument();
    // Said on the meal's own row, never in a toast over the page; no route takes a log back.
    const row = await lit();
    expect(row).toHaveAttribute("data-done", "m-wait");
    expect(row).toHaveTextContent("Logged");
    expect(within(row).queryByRole("button", { name: /Undo/ })).toBeNull();
    expect(document.querySelector(".fm-live")).toHaveTextContent("Logged");
    expect(document.querySelector(".food-toast")).toBeNull();
  });

  it("keeps a meal waiting when the sheet is closed, and discards it on the second tap", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({ date: localDate(), needs_review: [waiting()] }),
    );
    const del = vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    expect(screen.getByText("Needs review · tap to approve")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Sausage, sliced, almonds, grapes"));
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("m-wait"));
    await waitFor(() => expect(screen.queryByText("Sausage, sliced, almonds, grapes")).toBeNull());
  });

  it("holds Approve while the meal is still being counted", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({
        date: localDate(),
        needs_review: [waiting({ status: "estimating", items: [], kcal: null })],
      }),
    );
    vi.spyOn(api, "foodMeal").mockResolvedValue(
      waiting({ status: "estimating", items: [], kcal: null }),
    );
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Estimating…"));
    expect(screen.getByRole("button", { name: "Counting…" })).toBeDisabled();
  });
});

describe("FoodScreen F4: a count of nothing", () => {
  it("logs a meal that counted nothing as one 0 kcal line, named from its words", async () => {
    const failed = waiting({ status: "failed", items: [], kcal: null, note_text: "water" });
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({ date: localDate(), needs_review: [failed] }),
    );
    const zero = item({ id: "z", name: "water", kcal: 0, grams: null, source: "owner" });
    const add = vi
      .spyOn(api, "foodAddItem")
      .mockResolvedValue({ ...failed, items: [zero], kcal: 0 });
    const approve = vi.spyOn(api, "foodApproveMeal").mockResolvedValue({
      ...failed,
      status: "ready",
      items: [zero],
      kcal: 0,
      approved_at: new Date().toISOString(),
    });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("water"));
    const sheet = screen.getByRole("dialog");
    expect(within(sheet).getByRole("button", { name: "Approve and log" })).toBeDisabled();
    fireEvent.click(within(sheet).getByRole("button", { name: "Log as 0 kcal" }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith("m-wait"));
    expect(add).toHaveBeenCalledWith("m-wait", { name: "water", kcal: 0, plain: true });
  });

  it("adds a line and opens it to fix", async () => {
    const meal = waiting();
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({ date: localDate(), needs_review: [meal] }),
    );
    const extra = item({ id: "i-extra", name: "Something else", kcal: 0, position: 4 });
    vi.spyOn(api, "foodAddItem").mockResolvedValue({ ...meal, items: [...meal.items, extra] });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    fireEvent.click(screen.getByRole("button", { name: "Add a line" }));
    expect(await screen.findByText("Fix a line")).toBeInTheDocument();
    expect(screen.getByLabelText("What it is")).toHaveAttribute(
      "placeholder",
      expect.stringContaining("something else"),
    );
  });
});

describe("FoodScreen F4: typed meals and favorites", () => {
  it("sends a typed meal as words with no photo, for the box to count", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockResolvedValue(waiting({ status: "estimating", items: [], kcal: null }));
    vi.spyOn(api, "foodMeal").mockResolvedValue(waiting());
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText(/Nothing logged yet/);

    fireEvent.click(screen.getByRole("button", { name: "Type a meal" }));
    const sheet = screen.getByRole("dialog");
    expect(within(sheet).getByRole("button", { name: "Count calories" })).toBeDisabled();
    fireEvent.change(within(sheet).getByLabelText("What you ate"), {
      target: { value: "  2 eggs and toast " },
    });
    fireEvent.click(within(sheet).getByRole("button", { name: "Count calories" }));

    await waitFor(() => expect(create).toHaveBeenCalled());
    const sent = create.mock.calls[0]?.[0];
    expect(sent?.note).toBe("2 eggs and toast");
    expect(sent?.photos).toBeUndefined();
    expect(await screen.findByText("Needs review")).toBeInTheDocument();
  });

  it("offers a favorite by its name while typing, and logs it in one tap with Undo", async () => {
    vi.spyOn(api, "foodFavourites").mockResolvedValue([coffee]);
    const logged = lunch({ id: "m-coffee", kcal: 120, items: [item({ id: "c", name: "Latte" })] });
    // The day's reload after the log brings its row.
    vi.spyOn(api, "foodDay")
      .mockResolvedValueOnce(foodDay({ date: localDate() }))
      .mockResolvedValue(foodDay({ date: localDate(), meals: [logged] }));
    const log = vi.spyOn(api, "foodLogFavourite").mockResolvedValue(logged);
    const del = vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText(/Nothing logged yet/);

    fireEvent.click(screen.getByRole("button", { name: "Type a meal" }));
    fireEvent.change(screen.getByLabelText("What you ate"), { target: { value: "morning c" } });
    const match = within(screen.getByLabelText("Matching favorites")).getByRole("button");
    expect(match).toHaveTextContent("Morning coffee");
    fireEvent.click(match);

    await waitFor(() => expect(log).toHaveBeenCalled());
    expect(log.mock.calls[0]?.[0]).toBe("fav-coffee");
    const row = await lit();
    expect(row).toHaveTextContent("Logged");
    expect(row).toHaveAttribute("data-done", "m-coffee");
    fireEvent.click(within(row).getByRole("button", { name: "Undo log" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("m-coffee"));
    expect(document.querySelector(".fm-done")).toBeNull();
  });

  it("logs a favorite from the Log on Today, where its row says so until it settles", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.history.replaceState(null, "", "/?tab=log");
    vi.spyOn(api, "foodFavourites").mockResolvedValue([coffee]);
    vi.spyOn(api, "foodLog").mockResolvedValue(emptyLog());
    const logged = lunch({ id: "m-coffee", kcal: 120, items: [item({ id: "c", name: "Latte" })] });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [logged] }));
    vi.spyOn(api, "foodLogFavourite").mockResolvedValue(logged);
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText("Nothing logged yet.");
    fireEvent.click(screen.getByRole("button", { name: "Favorites" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByText("Morning coffee"));
    const row = await lit();
    expect(screen.getByRole("button", { name: "Today" })).toHaveAttribute("aria-pressed", "true");
    expect(row).toHaveAttribute("data-done", "m-coffee");
    // His pointer on the chip stops its time; off it, the rest runs out.
    const chip = row.querySelector(".fm-done-chip") as HTMLElement;
    fireEvent.pointerEnter(chip);
    await act(async () => {
      vi.advanceTimersByTime(DONE_MS * 2);
    });
    expect(document.querySelector(".fm-done")).not.toBeNull();
    fireEvent.pointerLeave(chip);
    await act(async () => {
      vi.advanceTimersByTime(DONE_MS);
    });
    expect(document.querySelector(".fm-done")).toBeNull();
  });

  it("makes a favorite from a logged meal's sheet, named by the owner", async () => {
    const meal = lunch();
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [meal] }));
    // The box's answer: the meal's own lines under his name.
    const picnic: Favourite = {
      id: "fav-picnic",
      name: "Picnic lunch",
      kcal: meal.kcal ?? 0,
      times_used: 0,
      last_used_at: null,
      items: meal.items.map(({ position, name, grams, kcal, protein_g, carbs_g, fat_g }) => ({
        position,
        name,
        grams: grams ?? 0,
        kcal: kcal ?? 0,
        protein_g: protein_g ?? 0,
        carbs_g: carbs_g ?? 0,
        fat_g: fat_g ?? 0,
      })),
    };
    let saved: Favourite[] = [];
    vi.spyOn(api, "foodFavourites").mockImplementation(async () => saved);
    const make = vi.spyOn(api, "foodCreateFavourite").mockImplementation(async () => {
      saved = [picnic];
      return picnic;
    });
    const unmake = vi.spyOn(api, "foodDeleteFavourite").mockImplementation(async () => {
      saved = [];
    });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Make a favorite" }),
    );
    const sheet = screen.getByRole("dialog");
    fireEvent.change(within(sheet).getByLabelText("Name"), { target: { value: "Picnic lunch" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save favorite" }));
    await waitFor(() => expect(make).toHaveBeenCalledWith("m-lunch", "Picnic lunch"));
    const row = await lit();
    expect(row).toHaveTextContent("Saved as a favorite");
    expect(row).toHaveAttribute("data-done", "m-lunch");
    // The row shows its star at once, from the box's answer, and its sheet matches it by its
    // lines: the meal itself was not logged from that favorite.
    expect(within(row).getByRole("img", { name: "favorite" })).toBeInTheDocument();
    fireEvent.click(screen.getByText("Sausage, sliced, almonds, grapes"));
    expect(
      within(screen.getByRole("dialog")).getByText("Picnic lunch").closest("p"),
    ).toHaveTextContent("Matches your favorite: Picnic lunch");
    expect(screen.queryByRole("button", { name: "Make a favorite" })).toBeNull();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "Undo favorite" }));
    await waitFor(() => expect(unmake).toHaveBeenCalledWith("fav-picnic"));
    // Taken back and read again from the box, the star goes and the offer returns.
    await waitFor(() => expect(screen.queryByRole("img", { name: "favorite" })).toBeNull());
    fireEvent.click(screen.getByText("Sausage, sliced, almonds, grapes"));
    expect(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Make a favorite" }),
    ).toBeInTheDocument();
  });

  it("names the favorite a meal was logged from, and holding it offers no second one", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "foodFavourites").mockResolvedValue([coffee]);
    const fromFav = lunch({ favourite: true, favourite_id: coffee.id });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [fromFav] }));
    render(<FoodScreen onClose={() => {}} />);
    const row = (await screen.findByText("Sausage, sliced, almonds, grapes")).closest("button");
    if (!row) throw new Error("no row");
    expect(within(row).getByRole("img", { name: "favorite" })).toBeInTheDocument();
    fireEvent.pointerDown(row);
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    fireEvent.pointerUp(row);
    expect(screen.queryByRole("button", { name: "Save favorite" })).toBeNull();
    fireEvent.click(row);
    const sheet = screen.getByRole("dialog");
    await waitFor(() =>
      expect(within(sheet).getByText(coffee.name).closest("p")).toHaveTextContent(
        `From your favorite: ${coffee.name}`,
      ),
    );
    expect(within(sheet).queryByRole("button", { name: "Make a favorite" })).toBeNull();
  });

  it("opens Make a favorite on a long press, and the press's click opens nothing else", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [lunch()] }));
    render(<FoodScreen onClose={() => {}} />);
    const row = (await screen.findByText("Sausage, sliced, almonds, grapes")).closest("button");
    if (!row) throw new Error("no row");
    fireEvent.pointerDown(row);
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    fireEvent.pointerUp(row);
    fireEvent.click(row);
    expect(screen.getByRole("button", { name: "Save favorite" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete meal" })).toBeNull();
  });

  it("offers no star on a meal still waiting for review", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({ date: localDate(), needs_review: [waiting()] }),
    );
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText("Needs review · tap to approve");
    expect(screen.queryByRole("button", { name: /a favorite$/ })).toBeNull();
  });

  it("lists favorites from the dock and renames one", async () => {
    vi.spyOn(api, "foodFavourites").mockResolvedValue([coffee]);
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const rename = vi
      .spyOn(api, "foodRenameFavourite")
      .mockResolvedValue({ ...coffee, name: "Coffee" });
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.click(screen.getByRole("button", { name: "Favorites" }));
    const sheet = screen.getByRole("dialog");
    expect(within(sheet).getByText("Morning coffee")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: "More for Morning coffee" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Rename" }));
    const field = within(sheet).getByLabelText("New name");
    fireEvent.change(field, { target: { value: "Coffee" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(rename).toHaveBeenCalledWith("fav-coffee", "Coffee"));
  });
});

describe("FoodScreen F4: tabs and the Log", () => {
  it("opens on the tab in the address, and shows the dock on Today and Log only", async () => {
    window.history.replaceState(null, "", "/?tab=log");
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    vi.spyOn(api, "foodLog").mockResolvedValue(emptyLog());
    render(<FoodScreen onClose={() => {}} />);
    expect(await screen.findByText("Nothing logged yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Log" })).toHaveAttribute("aria-pressed", "true");
    const dock = screen.getByRole("navigation", { name: "Log" });
    expect(
      within(dock)
        .getAllByRole("button")
        .map((b) => b.getAttribute("aria-label") ?? b.textContent),
    ).toEqual([
      expect.stringContaining("Weight"),
      expect.stringContaining("Favorites"),
      "Type a meal",
      "Photograph a meal",
    ]);
  });

  it("filters the Log, pages back, and opens a meal on its own day", async () => {
    window.history.replaceState(null, "", "/?tab=log");
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: "2026-12-01" }));
    const old = lunch({ id: "m-old", eaten_at: "2026-12-01T12:00:00.000Z" });
    const log = vi
      .spyOn(api, "foodLog")
      .mockResolvedValueOnce(
        emptyLog({
          days: [{ date: localDate(), meals: [], weights: [], burned_kcal: 2100 }],
          next_before: "2026-12-02",
        }),
      )
      .mockResolvedValueOnce(
        emptyLog({ days: [{ date: "2026-12-01", meals: [old], weights: [], burned_kcal: null }] }),
      )
      .mockResolvedValue(emptyLog());
    render(<FoodScreen onClose={() => {}} />);
    expect(await screen.findByText("0 eaten · 2,100 burned")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show older days" }));
    expect(await screen.findByText("Sausage, sliced, almonds, grapes")).toBeInTheDocument();
    expect(log.mock.calls[1]?.[1]).toMatchObject({ before: "2026-12-02" });
    expect(screen.queryByRole("button", { name: "Show older days" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    await waitFor(() => expect(log.mock.calls[2]?.[1]).toMatchObject({ kinds: ["review"] }));
    expect(await screen.findByText("Nothing is waiting for review.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "All" }));
    log.mockResolvedValueOnce(
      emptyLog({ days: [{ date: "2026-12-01", meals: [old], weights: [], burned_kcal: null }] }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Meals" }));
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    await waitFor(() => expect(day).toHaveBeenCalledWith("2026-12-01", expect.any(Number)));
    expect(screen.getByRole("button", { name: "Today" })).toHaveAttribute("aria-pressed", "true");
  });

  it("fixes a weigh-in from the Log", async () => {
    window.history.replaceState(null, "", "/?tab=log");
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const weighIn = {
      id: "w1",
      note_id: "nw",
      measured_at: new Date().toISOString(),
      value: 184.2,
      unit: "lb" as const,
    };
    vi.spyOn(api, "foodLog").mockResolvedValue(
      emptyLog({ days: [{ date: localDate(), meals: [], weights: [weighIn], burned_kcal: null }] }),
    );
    const patch = vi.spyOn(api, "foodPatchWeight").mockResolvedValue({ ...weighIn, value: 183.2 });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Weigh-in"));
    const sheet = screen.getByRole("dialog");
    expect(within(sheet).getByText("Fix weigh-in")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: "184.2 lb, tap to type" }));
    fireEvent.change(within(sheet).getByLabelText("Weight in lb"), { target: { value: "183.2" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save weight" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("w1", { value: 183.2, unit: "lb" }));
  });

  it("logs from the dock onto today on the Log tab, whatever day Today was left on", async () => {
    vi.spyOn(api, "foodDay").mockImplementation(async (date) => foodDay({ date }));
    vi.spyOn(api, "foodLog").mockResolvedValue(emptyLog());
    const log = vi.spyOn(api, "foodLogWeight").mockResolvedValue({
      id: "w9",
      note_id: "n9",
      measured_at: new Date().toISOString(),
      value: 180,
      unit: "lb",
    });
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.click(screen.getByRole("button", { name: "Previous day" }));
    await screen.findByText("Nothing was logged this day.");
    fireEvent.click(screen.getByRole("button", { name: "Log" }));
    await screen.findByText("Nothing logged yet.");
    const dock = screen.getByRole("navigation", { name: "Log" });
    fireEvent.click(within(dock).getByRole("button", { name: /Weight/ }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Save weight" }),
    );
    await waitFor(() => expect(log).toHaveBeenCalled());
    expect(log.mock.calls[0]?.[0]).not.toHaveProperty("measured_at");
  });

  it("drops an older page asked for under the last filter, and shows no eaten sum under Weight", async () => {
    window.history.replaceState(null, "", "/?tab=log");
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const weighIn = {
      id: "w1",
      note_id: "nw",
      measured_at: new Date().toISOString(),
      value: 184.2,
      unit: "lb" as const,
    };
    let late: (l: FoodLog) => void = () => {};
    vi.spyOn(api, "foodLog")
      .mockResolvedValueOnce(
        emptyLog({
          days: [{ date: localDate(), meals: [], weights: [], burned_kcal: 2100 }],
          next_before: "2026-12-02",
        }),
      )
      .mockReturnValueOnce(
        new Promise<FoodLog>((r) => {
          late = r;
        }),
      )
      .mockResolvedValueOnce(
        emptyLog({
          days: [{ date: localDate(), meals: [], weights: [weighIn], burned_kcal: 2100 }],
        }),
      );
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show older days" }));
    fireEvent.click(screen.getByRole("button", { name: "Weight", pressed: false }));
    expect(await screen.findByText("Weigh-in")).toBeInTheDocument();
    expect(screen.queryByText(/eaten/)).toBeNull();
    const old = lunch({ id: "m-old", eaten_at: "2026-12-01T12:00:00.000Z" });
    await act(async () =>
      late(
        emptyLog({ days: [{ date: "2026-12-01", meals: [old], weights: [], burned_kcal: null }] }),
      ),
    );
    expect(screen.queryByText("Sausage, sliced, almonds, grapes")).toBeNull();
  });
});
