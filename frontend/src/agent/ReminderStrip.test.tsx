import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type ChatReminder, type PhoneAlarm, api } from "../api/client";
import {
  ReminderStrip,
  countdown,
  phoneName,
  phoneRows,
  readTucked,
  remindersSet,
  repeatLine,
  ringStops,
  shortLeft,
  timelineSpan,
} from "./ReminderStrip";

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
  // Tucked is the default; the strip's own tests start from one the owner expanded.
  beforeEach(() => {
    localStorage.setItem("jb.reminders.open.s1", "1");
    vi.spyOn(api, "phoneAlarms").mockResolvedValue([]);
  });
  afterEach(() => {
    localStorage.clear();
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

  it("counts the reminders the newest message has finished setting", () => {
    const step = (name: string, ok?: boolean) => (ok === undefined ? { name } : { name, ok });
    expect(remindersSet([])).toBe(0);
    expect(
      remindersSet([
        { tools: [step("reminder", true)] },
        { tools: [step("reminder", true), step("reminder"), step("web_search", true)] },
      ]),
    ).toBe(1);
    // A failed set still lands, so the strip reads again and stays true.
    expect(remindersSet([{ tools: [step("reminder", false), step("reminder", true)] }])).toBe(2);
  });

  it("says how a repeating reminder repeats, and nothing for a one-off", () => {
    const hourly = { ...oven, every_minutes: 60, repeat_index: 2, repeat_count: 8 };
    expect(repeatLine(hourly)).toBe("every 1 h · 3 of 8");
    expect(repeatLine({ ...hourly, every_minutes: 90 })).toBe("every 1 h 30 min · 3 of 8");
    expect(repeatLine({ ...hourly, every_minutes: 15 })).toBe("every 15 min · 3 of 8");
    expect(repeatLine({ ...hourly, every_minutes: 1440 })).toBe("every day · 3 of 8");
    expect(repeatLine(oven)).toBeNull();
  });

  it("lists a repeating reminder with its cadence, and its X stops the repeat", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    const hourly = { ...laundry, every_minutes: 60, repeat_index: 0, repeat_count: 5 };
    vi.spyOn(api, "listReminders").mockResolvedValue([oven, hourly]);
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    expect(await screen.findByText(/every 1 h · 1 of 5/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Stop repeating Move the laundry" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel Check the oven" })).toBeInTheDocument();
  });

  it("shows nothing when the chat has no reminders", async () => {
    const list = vi.spyOn(api, "listReminders").mockResolvedValue([]);
    const { container } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await waitFor(() => expect(list).toHaveBeenCalledWith("s1"));
    expect(container).toBeEmptyDOMElement();
  });

  it("an expanded strip leads with the soonest, lists every one, and a tap on it tucks it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    vi.spyOn(api, "listReminders").mockResolvedValue([oven, laundry]);
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    const head = await screen.findByRole("button", {
      name: /^Tuck reminders away: Check the oven, in 1:2\d$/,
    });
    expect(head).not.toHaveAttribute("aria-expanded");
    expect(screen.queryByText(/^\+\d/)).not.toBeInTheDocument();
    expect(head.querySelector(".rem-count")?.textContent).toMatch(/^1:2\d$/);
    // No one-line state: the list is out whenever the strip is.
    expect(screen.getByText("Move the laundry")).toBeInTheDocument();
    expect(screen.getByText("2 set in this chat")).toBeInTheDocument();
    fireEvent.click(head);
    expect(screen.getByRole("button", { name: /^Show reminders: 2 set/ })).toBeInTheDocument();
    expect(readTucked("s1")).toBe(true);
  });

  it("moves and cancels from the open list, then reads the list again and tells the host", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    const list = vi
      .spyOn(api, "listReminders")
      .mockResolvedValueOnce([oven, laundry])
      .mockResolvedValue([laundry]);
    const move = vi.spyOn(api, "moveReminder").mockResolvedValue(oven);
    const cancel = vi.spyOn(api, "cancelReminder").mockResolvedValue();
    const changed = vi.fn();
    render(<ReminderStrip sessionId="s1" refreshKey="0" onChanged={changed} />);
    await screen.findAllByText("Check the oven");
    // The pencil opens the edit sheet; a nudge counts from the reminder's own time.
    fireEvent.click(screen.getByLabelText("Change the time of Check the oven"));
    expect(screen.getByRole("dialog", { name: "Change reminder" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "+15 min" }));
    await waitFor(() =>
      expect(move).toHaveBeenCalledWith(
        "s1",
        "r1",
        new Date(NOW + (85 + 15 * 60) * 1000).toISOString(),
      ),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    fireEvent.click(screen.getByLabelText("Cancel Move the laundry"));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("s1", "r2"));
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThanOrEqual(3));
    // The Chats list's timer chip re-reads after each one.
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
  });

  it("the edit sheet sets any later time, refuses a past one, and stays open on a failure", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    const move = vi
      .spyOn(api, "moveReminder")
      .mockRejectedValueOnce(new Error("offline"))
      .mockRejectedValueOnce(new ApiError(409, "a reminder can be at most 30 days ahead"))
      .mockResolvedValue(oven);
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await screen.findAllByText("Check the oven");
    fireEvent.click(screen.getByLabelText("Change the time of Check the oven"));
    const field = screen.getByLabelText("Go off at");
    fireEvent.change(field, { target: { value: "2026-12-19T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByRole("alert").textContent).toBe("Pick a time later than now.");
    expect(move).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: "2026-12-19T18:30" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Couldn't change that reminder.")).toBeInTheDocument();
    // A refusal says why.
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("A reminder can be at most 30 days ahead.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(move).toHaveBeenLastCalledWith("s1", "r1", new Date("2026-12-19T18:30").toISOString());
  });

  it("closes the sheet when its reminder leaves the list", async () => {
    vi.spyOn(api, "listReminders")
      .mockResolvedValueOnce([oven, laundry])
      .mockResolvedValue([laundry]);
    const { rerender } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await screen.findAllByText("Check the oven");
    fireEvent.click(screen.getByLabelText("Change the time of Check the oven"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // The oven went off: the next read no longer has it.
    rerender(<ReminderStrip sessionId="s1" refreshKey="1" />);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("cuts the countdown down for a row's chip", () => {
    expect(shortLeft(at(85), NOW)).toBe("1:25");
    expect(shortLeft(at(21 * 60), NOW)).toBe("21m");
    expect(shortLeft(at(111 * 60), NOW)).toBe("1h 51m");
    expect(shortLeft(at(2 * 3600), NOW)).toBe("2h");
    expect(shortLeft(at(3 * 86400), NOW)).toBe("3d");
  });

  it("puts every reminder on one track, from now to the last due", () => {
    expect(timelineSpan([oven, laundry], NOW)).toEqual({ start: NOW, end: NOW + 39 * 60_000 });
    // A reminder set long ago doesn't stretch the track back to its set time.
    expect(timelineSpan([{ ...oven, created_at: at(-86_400) }], NOW)).toEqual({
      start: NOW,
      end: NOW + 85_000,
    });
    // Nothing still to come, or nothing at all: no track.
    expect(timelineSpan([{ ...oven, fire_at: at(-5) }], NOW)).toBeNull();
    expect(timelineSpan([], NOW)).toBeNull();
  });

  it("lays the tucked ring out from when the reminders were set, a notch per reminder", () => {
    const later = (id: string, min: number) => ({
      ...laundry,
      id,
      fire_at: at(min * 60),
      created_at: at(-6 * 3600),
    });
    // Jeff's chat: one in 29 min, three bunched 13 to 16 hours out, all set 6 h ago.
    const four = [
      later("a", 29),
      later("b", 13 * 60 + 14),
      later("c", 15 * 60 + 14),
      later("d", 16 * 60 + 14),
    ];
    const ring = ringStops(four, NOW);
    const [a = 0, b = 0, c = 0, d = 0] = ring?.stops ?? [];
    // The last closes the circle at 12 o'clock, and every arc is wide enough to see.
    expect(d).toBe(360);
    expect(a).toBeGreaterThanOrEqual(30);
    expect(b - a).toBeGreaterThanOrEqual(30);
    expect(c - b).toBeGreaterThanOrEqual(30);
    expect(d - c).toBeGreaterThanOrEqual(30);
    // The first arc is drawn from 6° to 6° short of its notch. Time has come 6 h of the 6 h 29
    // min to the first, so the amber is that far along it.
    const share = (deg: number | undefined) => ((deg ?? 0) - 6) / (a - 12);
    expect(share(ring?.now)).toBeCloseTo(360 / 389, 2);
    // Just set, no amber; at the first one's time, the amber meets its notch.
    expect(share(ringStops(four, NOW - 6 * 3600_000)?.now)).toBe(0);
    expect(share(ringStops(four, NOW + 29 * 60_000 - 1)?.now)).toBeCloseTo(1, 3);
    // With no set time the ring starts now: no amber yet.
    const unset = four.map((r) => ({ ...r, created_at: null }));
    expect(share(ringStops(unset, NOW)?.now)).toBe(0);
    // Two due together still get an arc each.
    expect(ringStops([later("a", 10), later("b", 60), later("c", 60)], NOW)?.stops).toEqual([
      expect.any(Number),
      330,
      360,
    ]);
    // Once the first has gone off its notch goes, and the amber keeps on toward the next.
    const after = ringStops(four.slice(1), NOW + 60 * 60_000);
    expect(after?.stops).toHaveLength(3);
    expect(after?.now ?? 0).toBeGreaterThan(0);
    // A lone reminder is one notch at 12 o'clock with the amber filling toward it (35 s of 120).
    const lone = ringStops([oven], NOW);
    expect(lone?.stops).toEqual([360]);
    expect(((lone?.now ?? 0) - 6) / 348).toBeCloseTo(35 / 120, 2);
    // Nothing still to come: no layout, the ring is full.
    expect(ringStops([{ ...oven, fire_at: at(-5) }], NOW)).toBeNull();
  });

  it("draws one shared timeline on the head and a time-left chip per row", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    vi.spyOn(api, "listReminders").mockResolvedValue([oven, laundry]);
    const { container } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await screen.findAllByText("Check the oven");
    // One track, not a bar per row.
    expect(container.querySelectorAll(".rem-tl")).toHaveLength(1);
    expect(container.querySelector(".rem-bar")).toBeNull();
    const dots = [...container.querySelectorAll<HTMLElement>(".rem-tl-dot")];
    expect(dots).toHaveLength(2);
    // Both on the same scale: the oven near the start, the laundry at the end.
    expect(Number.parseFloat(dots[0]?.style.left ?? "")).toBeCloseTo((85 / (39 * 60)) * 100, 0);
    expect(Number.parseFloat(dots[1]?.style.left ?? "")).toBe(100);
    expect(dots[0]).toHaveClass("next");
    const chips = [...container.querySelectorAll(".rem-left")].map((c) => c.textContent);
    expect(chips[0]).toMatch(/^1:2\d$/);
    expect(chips[1]).toBe("39m");
    expect(container.querySelector(".rem-left")).toHaveClass("next");
    // The chip reads its time left in words, since the timeline is hidden from screen readers.
    expect(screen.getByRole("img", { name: "in 39 min" })).toHaveClass("rem-left");
    // Only the next and the last are labelled under the track.
    expect(container.querySelectorAll(".rem-tl-tick")).toHaveLength(2);
  });

  it("says so when a cancel fails, and keeps the reminder", async () => {
    vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    vi.spyOn(api, "cancelReminder").mockRejectedValue(new Error("500"));
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await screen.findAllByText("Check the oven");
    fireEvent.click(screen.getByLabelText("Cancel Check the oven"));
    expect(await screen.findByText("Couldn't cancel that reminder.")).toBeInTheDocument();
    expect(screen.getAllByText("Check the oven").length).toBeGreaterThan(0);
  });

  it("reads again when a turn ends, and once a reminder's time has passed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    const list = vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    const { rerender } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    await screen.findAllByText("Check the oven");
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

  describe("tucked away", () => {
    afterEach(() => localStorage.clear());

    const swipe = (el: Element, dx: number, dy = 0) => {
      fireEvent.touchStart(el, { touches: [{ clientX: 20, clientY: 20 }] });
      fireEvent.touchMove(el, { touches: [{ clientX: 20 + dx, clientY: 20 + dy }] });
      fireEvent.touchEnd(el);
    };

    it("a swipe right tucks the strip into a ringed bell, remembered per chat", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
      vi.spyOn(api, "listReminders").mockResolvedValue([oven, laundry]);
      render(<ReminderStrip sessionId="s1" refreshKey="0" />);
      const strip = await screen.findByRole("region", { name: "Reminders in this chat" });
      vi.spyOn(strip, "offsetWidth", "get").mockReturnValue(300);
      swipe(strip, 150);
      const bell = screen.getByRole("button", { name: /^Show reminders: 2 set, next in 1:2\d$/ });
      expect(screen.queryByRole("region")).not.toBeInTheDocument();
      expect(bell.textContent).toContain("2");
      // Two reminders, two arcs, each split into time gone by (amber) and still to come (gray).
      expect(bell.querySelectorAll(".rem-ring-fill")).toHaveLength(2);
      expect(bell.querySelectorAll(".rem-ring-later")).toHaveLength(2);
      expect(readTucked("s1")).toBe(true);
      // A chat the owner never expanded starts tucked.
      expect(readTucked("s2")).toBe(true);

      fireEvent.click(bell);
      expect(screen.getByRole("region", { name: "Reminders in this chat" })).toBeInTheDocument();
      expect(readTucked("s1")).toBe(false);
    });

    it("keeps the transcript where it was as the strip's row comes and goes", async () => {
      vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
      const shell = document.createElement("div");
      shell.className = "fb-shell";
      const chat = document.createElement("main");
      chat.className = "fb-chat";
      document.body.append(shell);
      render(<ReminderStrip sessionId="s1" refreshKey="0" />, { container: shell });
      shell.append(chat);
      // The transcript starts under the strip's row, or 54 px higher without it.
      vi.spyOn(chat, "getBoundingClientRect").mockImplementation(
        () => ({ top: shell.querySelector(".rem-strip") ? 120 : 66 }) as DOMRect,
      );
      Object.defineProperty(chat, "scrollHeight", { value: 2000 });
      Object.defineProperty(chat, "clientHeight", { value: 700 });
      Object.defineProperty(chat, "scrollTop", { value: 300, writable: true });
      const strip = await screen.findByRole("region", { name: "Reminders in this chat" });
      vi.spyOn(strip, "offsetWidth", "get").mockReturnValue(300);
      // The strip goes, the transcript's top rises 54 px, and it scrolls by the same.
      fireEvent.touchStart(strip, { touches: [{ clientX: 20, clientY: 20 }] });
      fireEvent.touchMove(strip, { touches: [{ clientX: 220, clientY: 20 }] });
      fireEvent.touchEnd(strip);
      expect(chat.scrollTop).toBe(246);
      fireEvent.click(screen.getByRole("button", { name: /^Show reminders/ }));
      expect(chat.scrollTop).toBe(300);
      shell.remove();
    });

    it("leaves a transcript at its foot to the chat's own follow, and runs fine with none", async () => {
      vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
      const shell = document.createElement("div");
      shell.className = "fb-shell";
      const chat = document.createElement("main");
      chat.className = "fb-chat";
      document.body.append(shell);
      render(<ReminderStrip sessionId="s1" refreshKey="0" />, { container: shell });
      shell.append(chat);
      vi.spyOn(chat, "getBoundingClientRect").mockImplementation(
        () => ({ top: shell.querySelector(".rem-strip") ? 120 : 66 }) as DOMRect,
      );
      Object.defineProperty(chat, "scrollHeight", { value: 2000 });
      Object.defineProperty(chat, "clientHeight", { value: 700 });
      Object.defineProperty(chat, "scrollTop", { value: 1290, writable: true });
      const strip = await screen.findByRole("region", { name: "Reminders in this chat" });
      vi.spyOn(strip, "offsetWidth", "get").mockReturnValue(300);
      fireEvent.touchStart(strip, { touches: [{ clientX: 20, clientY: 20 }] });
      fireEvent.touchMove(strip, { touches: [{ clientX: 220, clientY: 20 }] });
      fireEvent.touchEnd(strip);
      // 10 px from the foot: following a reply, so no nudge that would read as scrolling up.
      expect(chat.scrollTop).toBe(1290);
      chat.remove();
      fireEvent.click(screen.getByRole("button", { name: /^Show reminders/ }));
      expect(screen.getByRole("region")).toBeInTheDocument();
      shell.remove();
    });

    it("a short, leftward or mostly vertical drag leaves it, and does not tuck it", async () => {
      vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
      render(<ReminderStrip sessionId="s1" refreshKey="0" />);
      const strip = await screen.findByRole("region", { name: "Reminders in this chat" });
      vi.spyOn(strip, "offsetWidth", "get").mockReturnValue(300);
      swipe(strip, 60);
      swipe(strip, -200);
      swipe(strip, 120, 200);
      expect(screen.getByRole("region")).toBeInTheDocument();
      expect(readTucked("s1")).toBe(false);
      // The click a real drag ends in is swallowed rather than tucking the strip.
      swipe(strip, 60);
      fireEvent.click(screen.getByRole("button", { name: /^Tuck reminders away/ }));
      expect(screen.getByRole("region")).toBeInTheDocument();
    });

    it("opens tucked by default, rings when due, and the list can tuck it", async () => {
      localStorage.clear();
      vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW + 90_000 });
      vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
      const { unmount } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
      const bell = await screen.findByRole("button", {
        name: "Show reminders: 1 set, going off now",
      });
      expect(bell).toHaveClass("ringing");
      expect(screen.getByText("Check the oven · going off")).toBeInTheDocument();
      unmount();
      localStorage.setItem("jb.reminders.open.s1", "1");
      render(<ReminderStrip sessionId="s1" refreshKey="0" />);
      await screen.findAllByText("Check the oven");
      fireEvent.click(screen.getByRole("button", { name: "Tuck away" }));
      expect(readTucked("s1")).toBe(true);
    });
  });
});

describe("jerv's phone timers in the strip", () => {
  const timer: PhoneAlarm = {
    id: "p1",
    kind: "timer",
    label: "",
    minute: null,
    days: 0,
    zone: "America/New_York",
    duration_s: 120,
    fire_at: at(60),
    ring_at: null,
    sound: "beacon",
    snooze_min: 10,
    enabled: true,
    session_id: "s1",
    last_event: null,
    last_event_at: null,
    version: 1,
    deleted: false,
    next_ring: at(60),
  };
  beforeEach(() => localStorage.setItem("jb.reminders.open.s1", "1"));
  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("keeps this chat's timers and one-off alarms still to ring, and nothing else", () => {
    const rows = phoneRows(
      [
        timer,
        { ...timer, id: "rang", next_ring: null },
        { ...timer, id: "elsewhere", session_id: "s2" },
        { ...timer, id: "mine", session_id: null },
        { ...timer, id: "once", kind: "alarm", label: "Wake", next_ring: at(600) },
        { ...timer, id: "daily", kind: "alarm", days: 127, next_ring: at(900) },
      ],
      "s1",
    );
    expect(rows.map((r) => [r.id, r.message, r.fire_at])).toEqual([
      ["p1", "2 min timer", at(60)],
      ["once", "Wake", at(600)],
    ]);
  });

  it("names an unlabelled one by what it is", () => {
    expect(phoneName({ ...timer, duration_s: 90 * 60 })).toBe("1 h 30 min timer");
    expect(phoneName({ ...timer, duration_s: 3600 })).toBe("1 h timer");
    expect(phoneName({ ...timer, duration_s: 90 })).toBe("1 min 30 s timer");
    expect(phoneName({ ...timer, duration_s: 20 })).toBe("20 s timer");
    expect(phoneName({ ...timer, duration_s: null })).toBe("Timer");
    expect(phoneName({ ...timer, kind: "alarm", next_ring: null })).toBe("Alarm");
    const wake = new Date(2026, 11, 24, 6, 30).toISOString();
    const shown = new Date(wake).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(phoneName({ ...timer, kind: "alarm", next_ring: wake })).toBe(`${shown} alarm`);
  });

  it("tells the Chats list when a timer leaves the strip, which no turn would", async () => {
    vi.spyOn(api, "listReminders").mockResolvedValue([]);
    vi.spyOn(api, "phoneAlarms").mockResolvedValueOnce([timer]).mockResolvedValue([]);
    const changed = vi.fn();
    const { rerender } = render(
      <ReminderStrip sessionId="s1" refreshKey="0" onChanged={changed} />,
    );
    await screen.findByText("1 set in this chat");
    expect(changed).not.toHaveBeenCalled();
    rerender(<ReminderStrip sessionId="s1" refreshKey="1" onChanged={changed} />);
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
  });

  it("an older read landing last doesn't bring a canceled timer back", async () => {
    vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    let late: (rows: PhoneAlarm[]) => void = () => undefined;
    vi.spyOn(api, "phoneAlarms")
      .mockImplementationOnce(
        () =>
          new Promise((done) => {
            late = done;
          }),
      )
      .mockResolvedValue([]);
    const { rerender } = render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    rerender(<ReminderStrip sessionId="s1" refreshKey="1" />);
    expect(await screen.findByText("1 set in this chat")).toBeInTheDocument();
    await act(async () => late([timer]));
    expect(screen.getByText("1 set in this chat")).toBeInTheDocument();
  });

  it("lists them among the reminders by time, and its X cancels it on the phone", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    vi.spyOn(api, "listReminders").mockResolvedValue([oven, laundry]);
    const phones = vi
      .spyOn(api, "phoneAlarms")
      .mockResolvedValueOnce([timer])
      .mockResolvedValue([]);
    const gone = vi.spyOn(api, "deletePhoneAlarm").mockResolvedValue();
    const cancel = vi.spyOn(api, "cancelReminder").mockResolvedValue();
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    expect(
      await screen.findByRole("button", {
        name: /^Tuck reminders away: 2 min timer, in (1:00|0:[0-5]\d)$/,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText("3 set in this chat")).toBeInTheDocument();
    // Its end is fixed: no pencil, only the X.
    expect(screen.queryByLabelText("Change the time of 2 min timer")).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Cancel 2 min timer"));
    await waitFor(() => expect(gone).toHaveBeenCalledWith("p1"));
    expect(cancel).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByText("2 set in this chat")).toBeInTheDocument());
    expect(phones.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("shows the reminders all the same when the phone's list can't be read", async () => {
    vi.spyOn(api, "listReminders").mockResolvedValue([oven]);
    vi.spyOn(api, "phoneAlarms").mockRejectedValue(new ApiError(403, "owner only"));
    render(<ReminderStrip sessionId="s1" refreshKey="0" />);
    expect(await screen.findByText("1 set in this chat")).toBeInTheDocument();
  });

  it("re-reads when jerv's alarm call lands", () => {
    expect(remindersSet([{ tools: [{ name: "alarm", ok: true }] }])).toBe(1);
  });
});
