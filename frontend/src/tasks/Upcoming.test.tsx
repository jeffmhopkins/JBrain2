import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { UpcomingSection, upcomingCount } from "./Upcoming";
import { HOUR, ftBoard, ftRow } from "./ftTestData";
import { countUnseenFuture, loadViewed, markChatOpened } from "./viewed";

function mount(board = ftBoard(), only = false) {
  const onOpenChat = vi.fn();
  const onOpenTask = vi.fn();
  const onChanged = vi.fn();
  const onToast = vi.fn();
  render(
    <UpcomingSection
      board={board}
      only={only}
      onOpenChat={onOpenChat}
      onOpenTask={onOpenTask}
      onChanged={onChanged}
      onToast={onToast}
    />,
  );
  return { onOpenChat, onOpenTask, onChanged, onToast };
}

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("Upcoming", () => {
  it("groups by chat in the box's order, rows soonest first, each state as a pill", () => {
    mount();
    const heads = screen.getAllByRole("button", { name: /^Open the chat / });
    expect(heads.map((h) => h.textContent)).toEqual([
      expect.stringContaining("Health check-ins"),
      expect.stringContaining("Refund for the blender"),
      expect.stringContaining("Garden plan"),
    ]);
    // A firewalled chat wears its domain chip, a jerv chat its agent chip.
    expect(within(heads[0] as HTMLElement).getByText("Health")).toBeTruthy();
    expect(within(heads[1] as HTMLElement).getByText("Jerv")).toBeTruthy();
    expect(screen.getByText("Waiting · you’re in this chat")).toBeTruthy();
    expect(screen.getByText("Queued · 2nd in line")).toBeTruthy();
    expect(screen.getByText("Needs your OK")).toBeTruthy();
    expect(screen.getByText("Missed · it couldn’t start in time")).toBeTruthy();
    // The note's first line rides the time.
    expect(screen.getAllByText(/· look at the order page$/).length).toBeGreaterThan(0);
  });

  it("cancels with a 44px ✕, and a repeat's ✕ ends the series", async () => {
    const remove = vi.spyOn(api, "removeFutureTask").mockResolvedValue();
    const { onChanged, onToast } = mount();
    const x = screen.getByRole("button", {
      name: "Cancel series Check if spring swim sign-ups opened",
    });
    expect(x.className).toBe("ftu-x");
    fireEvent.click(x);
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(remove).toHaveBeenCalledWith("r-swim");
    expect(onToast).toHaveBeenCalledWith(
      "Canceled the series “Check if spring swim sign-ups opened”.",
    );
    // Two rows of the same name in one chat, each with its own ✕.
    expect(
      screen.getAllByRole("button", { name: "Cancel Check whether the blender refund landed" }),
    ).toHaveLength(2);
  });

  it("shows a repeat's glyph, cadence and runs left", () => {
    mount();
    expect(screen.getByText("Every 2 weeks · 3 of 6 left")).toBeTruthy();
    expect(screen.getAllByLabelText("Repeats").length).toBe(1);
  });

  it("offers Run now, Reschedule and Drop on a missed run", async () => {
    const run = vi.spyOn(api, "runFutureTaskNow").mockResolvedValue(ftRow());
    const remove = vi.spyOn(api, "removeFutureTask").mockResolvedValue();
    const { onOpenTask, onChanged } = mount();
    fireEvent.click(screen.getByRole("button", { name: "Reschedule" }));
    expect(onOpenTask.mock.calls[0]?.[0].id).toBe("r-missed");
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("r-missed"));
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Drop" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("r-missed"));
  });

  it("taps a row open to its sheet, an ask to its chat, and the head to the chat", () => {
    const { onOpenTask, onOpenChat } = mount();
    fireEvent.click(screen.getByRole("button", { name: /^Which seeds to start indoors: details/ }));
    expect(onOpenTask.mock.calls[0]?.[0].id).toBe("r-queued");
    fireEvent.click(screen.getByRole("button", { name: "Order seeds: open its chat" }));
    expect(onOpenChat).toHaveBeenCalledWith("c-garden", "jerv");
    fireEvent.click(screen.getByRole("button", { name: "Open the chat Health check-ins" }));
    expect(onOpenChat).toHaveBeenLastCalledWith("c-health", "jerv");
  });

  it("counts a hidden chat in one line, and Show reveals it", () => {
    mount();
    expect(screen.queryByText("Birthday shortlist")).toBeNull();
    expect(screen.getByText(/\+1 in a chat you hid from Tasks/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(screen.getByText("Birthday shortlist")).toBeTruthy();
    expect(screen.queryByText(/in a chat you hid/)).toBeNull();
    // Still counted either way: nothing that wakes the box is left out.
    expect(upcomingCount(ftBoard())).toBe(7);
  });

  it("shows the budget bar at 40 set, or whenever Upcoming is the filter", () => {
    mount(ftBoard({ open: 39 }));
    expect(screen.queryByRole("meter")).toBeNull();
    document.body.innerHTML = "";
    mount(ftBoard({ open: 40 }));
    expect(screen.getByRole("meter").getAttribute("aria-valuenow")).toBe("40");
    expect(screen.getByText(/of 50 set/).textContent).toBe("40 of 50 set");
    expect(screen.getByText("10 left")).toBeTruthy();
    document.body.innerHTML = "";
    mount(ftBoard({ open: 3 }), true);
    expect(screen.getByText(/of 50 set/).textContent).toBe("3 of 50 set");
  });

  it("folds what ran this week, each opening its chat", () => {
    const { onOpenChat } = mount();
    expect(screen.queryByText("Price check on the heater")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Ran this week/ }));
    expect(screen.getByText(/^Done · told you at /)).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Price check on the heater: open its chat" }),
    );
    expect(onOpenChat).toHaveBeenCalledWith("c-heater", "jerv");
  });
});

describe("the Tasks badge's future part", () => {
  it("counts a finished future task until its chat opens here", () => {
    const ran = [{ session_id: "c1", finished_at: new Date(Date.now() - HOUR).toISOString() }];
    expect(countUnseenFuture(ran, loadViewed())).toBe(1);
    markChatOpened("c1");
    expect(countUnseenFuture(ran, loadViewed())).toBe(0);
    // A run that finished after the chat was last opened counts again.
    markChatOpened("c1", new Date(Date.now() - 2 * HOUR));
    expect(countUnseenFuture(ran, loadViewed())).toBe(1);
  });
});
