import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type DoneNote, LONG_PRESS_MS, MealsCard, slots } from "./MealsCard";
import { item, lunch } from "./testMeals";
import type { Meal } from "./types";

const at = (h: number, m: number) => new Date(new Date().setHours(h, m, 0, 0)).toISOString();

function coffee(id: string, h: number, m: number, over: Partial<Meal> = {}): Meal {
  return lunch({
    id,
    eaten_at: at(h, m),
    meal_label: "breakfast",
    photo_attachment_id: null,
    kcal: 40,
    protein_g: 1,
    items: [item({ id: `${id}-1`, name: "Black coffee", kcal: 40 })],
    ...over,
  });
}

function card(meals: Meal[], over: Partial<Parameters<typeof MealsCard>[0]> = {}) {
  const onOpen = vi.fn();
  render(
    <MealsCard
      meals={meals}
      isToday
      photoOf={(m) => (m.photo_attachment_id ? `blob:${m.id}` : null)}
      unsaved={new Set()}
      stale={new Set()}
      onOpen={onOpen}
      onHold={() => undefined}
      {...over}
    />,
  );
  return { c: screen.getByRole("region", { name: "Meals" }), onOpen };
}

afterEach(() => vi.useRealTimers());

describe("MealsCard", () => {
  it("groups meals by slot, totals a slot only with more than one, and marks fixed and favorite", () => {
    const fixed = coffee("c2", 10, 12, {
      items: [item({ id: "c2-1", name: "Black coffee", kcal: 40, source: "owner" })],
    });
    const meals = [coffee("c1", 7, 19, { favourite: true }), fixed, lunch()];
    const { c, onOpen } = card(meals);
    expect(within(c).getByText("3 entries · 820 kcal")).toBeInTheDocument();
    const breakfast = within(c).getByText("Breakfast").closest(".fm-slot") as HTMLElement;
    expect(breakfast).toHaveTextContent("7:19 AM – 10:12 AM");
    expect(within(breakfast).getByText("80 kcal")).toBeInTheDocument();
    expect(within(breakfast).getByText("fixed")).toBeInTheDocument();
    expect(within(breakfast).getByRole("img", { name: "favorite" })).toBeInTheDocument();
    expect(within(breakfast).getAllByText(/1 g protein/)).toHaveLength(2);
    // A meal with no photo gets the food icon its words call for; a photo always wins.
    expect(breakfast.querySelector("img")).toBeNull();
    const icons = [...breakfast.querySelectorAll("[data-food-icon]")];
    expect(icons.map((i) => i.getAttribute("data-food-icon"))).toEqual(["coffee", "coffee"]);
    expect(icons[0]).toHaveClass("fm-thumb", "food-ico-drink");
    const lunchSlot = within(c).getByText("Lunch").closest(".fm-slot") as HTMLElement;
    expect(lunchSlot.querySelector("img.fm-thumb")).not.toBeNull();
    expect(lunchSlot.querySelector("[data-food-icon]")).toBeNull();
    expect(lunchSlot.querySelector("em")).toBeNull();
    expect(within(lunchSlot).getByText("28 g protein")).toBeInTheDocument();
    // The strip: a dot per counted meal, and now on a live day.
    expect(c.querySelectorAll(".fm-strip-dot")).toHaveLength(3);
    expect(c.querySelector(".fm-strip-now")).not.toBeNull();
    fireEvent.click(within(lunchSlot).getByText("Sausage, sliced, almonds, grapes"));
    expect(onOpen).toHaveBeenCalledWith(meals[2]);
  });

  it("shows a waiting meal as needing review, in no total", () => {
    const { c } = card([coffee("c1", 7, 19, { approved_at: null })]);
    expect(within(c).getByText("0 entries · 1 to review")).toBeInTheDocument();
    expect(within(c).getByText("Needs review · tap to approve")).toBeInTheDocument();
    expect(c.querySelectorAll(".fm-strip-dot")).toHaveLength(0);
  });

  it("says nothing was logged, as a live morning or a past day", () => {
    const { c } = card([]);
    expect(c).toHaveTextContent("Nothing logged yet. Photo or Type below.");
    expect(c.querySelector(".fm-strip")).toBeNull();
  });

  it("draws no now on a past day", () => {
    const { c } = card([coffee("c1", 7, 19)], { isToday: false });
    expect(c.querySelector(".fm-strip-now")).toBeNull();
  });

  it("opens Make a favorite on a held press, and that press's click opens nothing", () => {
    vi.useFakeTimers();
    const hold = vi.fn();
    const meal = coffee("c1", 7, 19);
    const { c, onOpen } = card([meal], { onHold: () => hold });
    const row = c.querySelector("[data-meal=c1]") as HTMLElement;
    fireEvent.pointerDown(row);
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS));
    fireEvent.pointerUp(row);
    fireEvent.click(row);
    expect(hold).toHaveBeenCalledTimes(1);
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("puts the newest slot and the newest meal in it on top", () => {
    const late = lunch({ id: "snack", meal_label: "snack", eaten_at: at(15, 0) });
    const early = coffee("c1", 7, 0);
    const later = coffee("c2", 9, 30);
    const got = slots([early, late, later]);
    expect(got.map((s) => s.label)).toEqual(["snack", "breakfast"]);
    expect(got[1]?.meals.map((m) => m.id)).toEqual(["c2", "c1"]);
  });
});

describe("a meal just logged, said on its own row", () => {
  afterEach(() => vi.restoreAllMocks());

  function scrolls() {
    const seen: ScrollIntoViewOptions[] = [];
    Element.prototype.scrollIntoView = vi.fn((o?: boolean | ScrollIntoViewOptions) => {
      if (typeof o === "object") seen.push(o);
    });
    return seen;
  }

  const logged = (id: string): DoneNote => ({
    id,
    kind: "log",
    text: "Logged",
    undo: async () => undefined,
  });

  function cardWith(meals: Meal[], props: Partial<Parameters<typeof MealsCard>[0]>) {
    const base = {
      meals,
      isToday: true,
      photoOf: () => null,
      unsaved: new Set<string>(),
      stale: new Set<string>(),
      onOpen: vi.fn(),
      onHold: () => undefined,
    };
    const view = render(<MealsCard {...base} {...props} />);
    return {
      ...view,
      again: (next: Partial<Parameters<typeof MealsCard>[0]>) =>
        view.rerender(<MealsCard {...base} {...props} {...next} />),
    };
  }

  it("lights only that row, with its chip and a labeled Undo, and brings it into view", () => {
    const seen = scrolls();
    const onUndo = vi.fn();
    const done = logged("b");
    const { c } = card([coffee("a", 7, 0), coffee("b", 8, 0)], { done, onUndo });
    const rows = c.querySelectorAll(".fm-row");
    expect(rows).toHaveLength(2);
    expect([...c.querySelectorAll(".fm-done")].map((r) => r.getAttribute("data-done"))).toEqual([
      "b",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Undo log" }));
    expect(onUndo).toHaveBeenCalledWith(done);
    expect(seen).toEqual([{ block: "nearest", behavior: "smooth" }]);
  });

  it("names a favorite's Undo for what it takes back", () => {
    scrolls();
    card([coffee("a", 7, 0)], {
      done: { id: "a", kind: "favorite", text: "Saved as a favorite", undo: async () => {} },
    });
    expect(screen.getByRole("button", { name: "Undo favorite" })).toBeInTheDocument();
  });

  it("says it in a live region that is there before and after", () => {
    scrolls();
    const { again } = cardWith([coffee("a", 7, 0)], {});
    const live = document.querySelector(".fm-live");
    expect(live).toHaveAttribute("aria-live", "polite");
    expect(live).toHaveTextContent("");
    again({ done: logged("a") });
    expect(document.querySelector(".fm-live")).toBe(live);
    expect(live).toHaveTextContent("Black coffee: Logged");
    again({ done: null });
    expect(document.querySelector(".fm-live")).toBe(live);
    expect(live).toHaveTextContent("");
  });

  it("keeps the row's button through the light, so a press held as the chip clears holds once", () => {
    vi.useFakeTimers();
    scrolls();
    const onHold = vi.fn();
    const { again } = cardWith([coffee("a", 7, 0)], { done: logged("a"), onHold: () => onHold });
    const row = document.querySelector('[data-meal="a"]') as HTMLElement;
    fireEvent.pointerDown(row);
    act(() => {
      vi.advanceTimersByTime(LONG_PRESS_MS / 2);
    });
    again({ done: null });
    expect(document.querySelector('[data-meal="a"]')).toBe(row);
    act(() => {
      vi.advanceTimersByTime(LONG_PRESS_MS);
    });
    expect(onHold).toHaveBeenCalledTimes(1);
  });

  it("drops a press still held when the row goes", () => {
    vi.useFakeTimers();
    const onHold = vi.fn();
    const { again } = cardWith([coffee("a", 7, 0)], { onHold: () => onHold });
    fireEvent.pointerDown(document.querySelector('[data-meal="a"]') as HTMLElement);
    again({ meals: [] });
    act(() => {
      vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    });
    expect(onHold).not.toHaveBeenCalled();
  });

  it("stops its time while the chip has the pointer or focus", () => {
    scrolls();
    const onDonePause = vi.fn();
    card([coffee("a", 7, 0)], { done: logged("a"), onDonePause });
    const undo = screen.getByRole("button", { name: "Undo log" });
    const chip = undo.closest(".fm-done-chip") as HTMLElement;
    fireEvent.pointerEnter(chip);
    expect(onDonePause).toHaveBeenLastCalledWith(true);
    fireEvent.focus(undo);
    fireEvent.pointerLeave(chip);
    // Still focused: still paused.
    expect(onDonePause).toHaveBeenLastCalledWith(true);
    fireEvent.blur(undo);
    expect(onDonePause).toHaveBeenLastCalledWith(false);
  });

  it("gives focus back to the row when the chip goes from under it", () => {
    scrolls();
    const { again } = cardWith([coffee("a", 7, 0)], { done: logged("a") });
    const undo = screen.getByRole("button", { name: "Undo log" });
    undo.focus();
    fireEvent.focus(undo);
    again({ done: null });
    expect(document.activeElement).toBe(document.querySelector('[data-meal="a"]'));
  });

  it("jumps rather than glides under reduced motion", () => {
    const seen = scrolls();
    vi.spyOn(window, "matchMedia").mockImplementation(
      (q: string) => ({ matches: q.includes("reduce") }) as MediaQueryList,
    );
    card([coffee("a", 7, 0)], { done: { id: "a", kind: "log", text: "Logged" } });
    expect(seen).toEqual([{ block: "nearest", behavior: "auto" }]);
  });

  it("says nothing until its row is on the card", () => {
    const seen = scrolls();
    const { c } = card([coffee("a", 7, 0)], { done: { id: "gone", kind: "log", text: "Logged" } });
    expect(c.querySelector(".fm-done")).toBeNull();
    expect(document.querySelector(".fm-live")).toHaveTextContent("");
    expect(seen).toEqual([]);
  });
});
