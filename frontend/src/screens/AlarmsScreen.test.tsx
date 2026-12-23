import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PhoneAlarm } from "../api/client";
import { AlarmsScreen, clock, dayWord, inWords, nextLocal, repeatText } from "./AlarmsScreen";

// The phone's alarms. What has to be right: the next-alarm line, every field reaching the box
// in its own encoding (minutes after midnight, Monday-first bits), a switch that switches, a
// delete that is never one stray tap, a timer that counts down and can be cancelled, and
// jerv's chat one tap away.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const NOW = new Date(2026, 11, 22, 23, 18); // Tue 22 Dec, 11:18 PM local

function row(over: Partial<PhoneAlarm>): PhoneAlarm {
  return {
    id: "a1",
    kind: "alarm",
    label: "Wake up",
    minute: 390,
    days: 0x1f,
    zone: "America/New_York",
    duration_s: null,
    fire_at: null,
    ring_at: null,
    sound: "beacon",
    snooze_min: 10,
    enabled: true,
    session_id: null,
    last_event: null,
    last_event_at: null,
    version: 1,
    deleted: false,
    next_ring: new Date(2026, 11, 23, 6, 30).toISOString(),
    ...over,
  };
}

const WAKE = row({});
const SWIM = row({
  id: "a2",
  label: "Quorra's swim bag",
  minute: 435,
  days: 0b10101,
  session_id: "0b8f4a2e-1c3d-4e5f-8a9b-0c1d2e3f4a5b",
  next_ring: new Date(2026, 11, 23, 7, 15).toISOString(),
});
const PASTA = row({
  id: "t1",
  kind: "timer",
  label: "Pasta",
  minute: null,
  days: 0,
  duration_s: 600,
  fire_at: new Date(NOW.getTime() + 461_000).toISOString(),
  next_ring: null,
});

function fakeBox(seed: PhoneAlarm[]) {
  const state = { rows: [...seed], sent: [] as [string, string, unknown][] };
  const handler = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    if (method !== "GET") state.sent.push([method, path, body]);
    if (path === "/api/alarms" && method === "GET") return json(state.rows);
    if (path === "/api/alarms" && method === "POST") return json(row({ id: "new", ...body }), 201);
    if (path === "/api/alarms/timers" && method === "POST") return json(PASTA, 201);
    const one = /^\/api\/alarms\/([^/]+)$/.exec(path);
    if (one && method === "PATCH") {
      state.rows = state.rows.map((r) => (r.id === one[1] ? { ...r, ...body } : r));
      return json(state.rows.find((r) => r.id === one[1]));
    }
    if (one && method === "DELETE") {
      state.rows = state.rows.filter((r) => r.id !== one[1]);
      return new Response(null, { status: 204 });
    }
    return json({ detail: "unexpected" }, 500);
  };
  return { state, handler };
}

describe("the alarm words", () => {
  it("speaks the box's Monday-first mask", () => {
    expect(repeatText(0)).toBe("Once");
    expect(repeatText(0x1f)).toBe("Weekdays");
    expect(repeatText(0x60)).toBe("Weekends");
    expect(repeatText(0x7f)).toBe("Every day");
    expect(repeatText(0b10101)).toBe("Mon, Wed, Fri");
  });

  it("is 12-hour, with midnight and noon as 12", () => {
    expect(clock(0)).toEqual({ time: "12:00", half: "AM" });
    expect(clock(390)).toEqual({ time: "6:30", half: "AM" });
    expect(clock(720)).toEqual({ time: "12:00", half: "PM" });
    expect(clock(1310)).toEqual({ time: "9:50", half: "PM" });
  });

  it("says how long, and which day", () => {
    expect(inWords(7 * 3_600_000 + 12 * 60_000)).toBe("7 h 12 min");
    expect(inWords(20_000)).toBe("under a minute");
    expect(inWords(3_600_000)).toBe("1 h");
    expect(dayWord(new Date(2026, 11, 23, 6, 30), NOW)).toBe("Tomorrow");
    // Across the spring-forward night the gap is 23 hours, still one calendar day.
    expect(dayWord(new Date(2027, 2, 15, 0, 30), new Date(2027, 2, 14, 0, 10))).toBe("Tomorrow");
    expect(dayWord(new Date(2026, 11, 22, 23, 50), NOW)).toBe("Today");
  });

  it("finds a draft alarm's next ring on this device's clock", () => {
    expect(nextLocal(390, 0, NOW)).toEqual(new Date(2026, 11, 23, 6, 30));
    // Weekends only: from a Tuesday night, Saturday.
    expect(nextLocal(390, 0x60, NOW)).toEqual(new Date(2026, 11, 26, 6, 30));
  });
});

describe("the Alarms screen", () => {
  let box: ReturnType<typeof fakeBox>;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    box = fakeBox([WAKE, SWIM, PASTA]);
    vi.stubGlobal("fetch", vi.fn(box.handler));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("leads with the next alarm, then timers, then alarms, jerv's marked", async () => {
    render(<AlarmsScreen onOpenSession={vi.fn()} />);
    expect(await screen.findByText("Next alarm in 7 h 12 min")).toBeTruthy();
    expect(screen.getByText(/Tomorrow 6:30 AM · Wake up/)).toBeTruthy();
    expect(screen.getByText("Timers · 1 running")).toBeTruthy();
    expect(screen.getByText("7:41")).toBeTruthy();
    expect(screen.getByText("Alarms · 2 on")).toBeTruthy();
    expect(screen.getByText(/Quorra's swim bag · Mon, Wed, Fri/)).toBeTruthy();
    expect(screen.getAllByText("jerv")).toHaveLength(1);
  });

  it("switches an alarm off", async () => {
    render(<AlarmsScreen onOpenSession={vi.fn()} />);
    fireEvent.click(await screen.findByRole("switch", { name: "Alarm 6:30 AM, on" }));
    await waitFor(() =>
      expect(box.state.sent).toContainEqual(["PATCH", "/api/alarms/a1", { enabled: false }]),
    );
    expect(await screen.findByRole("switch", { name: "Alarm 6:30 AM, off" })).toBeTruthy();
  });

  it("cancels a running timer", async () => {
    render(<AlarmsScreen onOpenSession={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel Pasta" }));
    await waitFor(() => expect(box.state.sent).toContainEqual(["DELETE", "/api/alarms/t1", null]));
  });

  it("adds an alarm in the box's encoding", async () => {
    render(<AlarmsScreen onOpenSession={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Alarm$/ }));
    const sheet = within(await screen.findByRole("dialog"));
    fireEvent.click(sheet.getByRole("button", { name: "Hour down" })); // 7 → 6
    fireEvent.click(sheet.getByRole("button", { name: "Minute up" })); // :00 → :05
    fireEvent.click(sheet.getByRole("button", { name: "PM" }));
    fireEvent.click(sheet.getByRole("button", { name: "Monday" }));
    fireEvent.click(sheet.getByRole("button", { name: "Friday" }));
    fireEvent.change(sheet.getByPlaceholderText("Alarm"), { target: { value: "  Gym  " } });
    fireEvent.click(sheet.getByRole("button", { name: "Rise" }));
    fireEvent.click(sheet.getByRole("button", { name: "Longer snooze" }));
    fireEvent.click(sheet.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(box.state.sent.some(([m, p]) => m === "POST" && p === "/api/alarms")).toBe(true),
    );
    const [, , sent] = box.state.sent.find(([m, p]) => m === "POST" && p === "/api/alarms") as [
      string,
      string,
      Record<string, unknown>,
    ];
    expect(sent).toMatchObject({
      minute: 18 * 60 + 5,
      days: 0b10001,
      label: "Gym",
      sound: "rise",
      snooze_min: 11,
    });
    expect(typeof sent.zone).toBe("string");
  });

  it("deletes only on a second tap", async () => {
    render(<AlarmsScreen onOpenSession={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit alarm 6:30 AM" }));
    const sheet = within(await screen.findByRole("dialog"));
    fireEvent.click(sheet.getByRole("button", { name: "Delete" }));
    expect(box.state.sent.some(([m]) => m === "DELETE")).toBe(false);
    fireEvent.click(sheet.getByRole("button", { name: "Tap again to delete" }));
    await waitFor(() => expect(box.state.sent).toContainEqual(["DELETE", "/api/alarms/a1", null]));
  });

  it("opens the chat jerv set an alarm in", async () => {
    const onOpenSession = vi.fn();
    render(<AlarmsScreen onOpenSession={onOpenSession} />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit alarm 7:15 AM" }));
    fireEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Open chat" }),
    );
    expect(onOpenSession).toHaveBeenCalledWith(SWIM.session_id);
  });

  it("starts a timer from a preset", async () => {
    render(<AlarmsScreen onOpenSession={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Timer$/ }));
    const sheet = within(await screen.findByRole("dialog"));
    fireEvent.click(sheet.getByRole("button", { name: "5 min" }));
    fireEvent.change(sheet.getByPlaceholderText("Timer"), { target: { value: "Tea" } });
    fireEvent.click(sheet.getByRole("button", { name: "Start" }));
    await waitFor(() =>
      expect(box.state.sent).toContainEqual([
        "POST",
        "/api/alarms/timers",
        { seconds: 300, label: "Tea" },
      ]),
    );
  });
});
