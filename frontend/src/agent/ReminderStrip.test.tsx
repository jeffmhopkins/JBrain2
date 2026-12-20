import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type ChatReminder, api } from "../api/client";
import { ReminderStrip, countdown, progress } from "./ReminderStrip";

const NOW = Date.parse("2026-12-19T15:31:35");
const at = (sec: number) => new Date(NOW + sec * 1000).toISOString();
const oven: ChatReminder = {
  id: "r1",
  message: "Check the oven",
  fire_at: at(85),
  created_at: at(-35),
  notified: false,
};
const laundry: ChatReminder = {
  id: "r2",
  message: "Move the laundry",
  fire_at: at(39 * 60),
  created_at: at(-35),
  notified: false,
};

describe("the reminder strip", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("says how long is left the way a timer does", () => {
    expect(countdown(at(85), NOW)).toBe("1:25");
    expect(countdown(at(9), NOW)).toBe("0:09");
    expect(countdown(at(-1), NOW)).toBe("now");
    expect(countdown(at(39 * 60 - 2), NOW)).toBe("39 min");
    expect(countdown(at(2 * 3600), NOW)).toBe("2 h");
    expect(countdown(at(2 * 3600 + 5 * 60), NOW)).toBe("2 h 5 min");
    expect(countdown(at(3 * 86400), NOW)).toBe("3 days");
    expect(countdown(at(30 * 3600), NOW)).toBe("1 day");
  });

  it("measures how far along a reminder is from when it was set", () => {
    expect(progress(oven, NOW)).toBeCloseTo(35 / 120);
    expect(progress(oven, NOW + 200_000)).toBe(1);
    expect(progress({ ...oven, created_at: null }, NOW)).toBe(0);
  });

  it("shows nothing when the chat has no reminders", async () => {
    const list = vi.spyOn(api, "listReminders").mockResolvedValue([]);
    const { container } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await waitFor(() => expect(list).toHaveBeenCalledWith("s1"));
    expect(container).toBeEmptyDOMElement();
  });

  it("pins the soonest one with its countdown, and opens every one", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    vi.spyOn(api, "listReminders").mockResolvedValue([oven, laundry]);
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    expect(await screen.findByText("Check the oven")).toBeInTheDocument();
    expect(screen.getByText("+1")).toBeInTheDocument();
    expect(screen.getByText(/^1:2\d$/)).toBeInTheDocument();
    const head = screen.getByRole("button", { expanded: false });
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Move the laundry")).toBeInTheDocument();
    expect(screen.getByText("2 set in this chat")).toBeInTheDocument();
  });

  it("snoozes and cancels from the open list, then reads the list again and tells the host", async () => {
    const list = vi
      .spyOn(api, "listReminders")
      .mockResolvedValueOnce([oven, laundry])
      .mockResolvedValue([laundry]);
    const snooze = vi.spyOn(api, "snoozeReminder").mockResolvedValue(oven);
    const cancel = vi.spyOn(api, "cancelReminder").mockResolvedValue();
    const changed = vi.fn();
    render(<ReminderStrip sessionId="s1" refreshKey="0" onChanged={changed} />);
    fireEvent.click(await screen.findByRole("button", { expanded: false }));
    fireEvent.click(screen.getByLabelText("Snooze Check the oven five minutes"));
    await waitFor(() => expect(snooze).toHaveBeenCalledWith("s1", "r1", 5));
    fireEvent.click(screen.getByLabelText("Cancel Move the laundry"));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("s1", "r2"));
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThanOrEqual(3));
    // The Chats list's timer chip re-reads after each one.
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
  });

  it("says so when a cancel fails, and keeps the reminder", async () => {
    vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    vi.spyOn(api, "cancelReminder").mockRejectedValue(new Error("500"));
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    fireEvent.click(await screen.findByRole("button", { expanded: false }));
    fireEvent.click(screen.getByLabelText("Cancel Check the oven"));
    expect(await screen.findByText("Couldn't cancel that reminder.")).toBeInTheDocument();
    expect(screen.getAllByText("Check the oven").length).toBeGreaterThan(0);
  });

  it("reads again when a turn ends, and once a reminder's time has passed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    const list = vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    const { rerender } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await screen.findByText("Check the oven");
    const before = list.mock.calls.length;
    rerender(<ReminderStrip sessionId="s1" refreshKey="1" />);
    await waitFor(() => expect(list.mock.calls.length).toBe(before + 1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(90_000);
    });
    expect(list.mock.calls.length).toBeGreaterThan(before + 1);
    expect(screen.getByText("Going off")).toBeInTheDocument();
    // Still due and its turn not started: the strip keeps asking until it lets go.
    const due = list.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(31_000);
    });
    expect(list.mock.calls.length).toBeGreaterThanOrEqual(due + 2);
  });
});
