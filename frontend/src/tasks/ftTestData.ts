// Made-up future-task rows for the Tasks page's tests (Upcoming, the detail sheet, TasksScreen).
import type { FutureTaskBoard, FutureTaskRow } from "../api/client";

export const HOUR = 3_600_000;
export const DAY = 24 * HOUR;

export function ftRow(over: Partial<FutureTaskRow> = {}): FutureTaskRow {
  return {
    id: "r1",
    series_id: null,
    session_id: "c-blender",
    chat_title: "Refund for the blender",
    agent: "jerv",
    domain: "general",
    title: "Check whether the blender refund landed",
    note: "look at the order page\nthen the bank",
    fire_at: new Date(Date.now() + 3 * DAY).toISOString(),
    state: "scheduled",
    place: null,
    late_hours: 6,
    late_until: null,
    notify_done: true,
    every_minutes: null,
    repeat_count: null,
    repeat_index: null,
    runs_left: null,
    next_at: null,
    last_at: null,
    finished_at: null,
    last_error: null,
    set_by: "owner_turn",
    created_at: null,
    ...over,
  };
}

export function ftBoard(over: Partial<FutureTaskBoard> = {}): FutureTaskBoard {
  const due = new Date(Date.now() - 4 * 60_000).toISOString();
  return {
    upcoming: [
      {
        session_id: "c-health",
        title: "Health check-ins",
        agent: "jerv",
        domain: "health",
        listed: true,
        rows: [
          ftRow({
            id: "r-missed",
            session_id: "c-health",
            title: "Ask how the new shoes feel",
            fire_at: new Date(Date.now() - DAY).toISOString(),
            late_until: new Date(Date.now() - DAY + 6 * HOUR).toISOString(),
            state: "missed",
          }),
        ],
      },
      {
        session_id: "c-blender",
        title: "Refund for the blender",
        agent: "jerv",
        domain: "general",
        listed: true,
        rows: [
          ftRow({ id: "r-wait", fire_at: due, state: "waiting", place: 1 }),
          ftRow({ id: "r-later" }),
        ],
      },
      {
        session_id: "c-garden",
        title: "Garden plan",
        agent: "jerv",
        domain: "general",
        listed: true,
        rows: [
          ftRow({
            id: "r-queued",
            session_id: "c-garden",
            title: "Which seeds to start indoors",
            fire_at: due,
            state: "queued",
            place: 2,
          }),
          ftRow({
            id: "r-swim",
            session_id: "c-garden",
            series_id: "s-swim",
            title: "Check if spring swim sign-ups opened",
            every_minutes: 14 * 24 * 60,
            repeat_count: 6,
            repeat_index: 3,
            runs_left: 3,
          }),
          ftRow({ id: "r-ask", session_id: "c-garden", title: "Order seeds", state: "asking" }),
        ],
      },
      {
        session_id: "c-quiet",
        title: "Gift ideas",
        agent: "jerv",
        domain: "general",
        listed: false,
        rows: [ftRow({ id: "r-hidden", session_id: "c-quiet", title: "Birthday shortlist" })],
      },
    ],
    ran: [
      ftRow({
        id: "r-done",
        session_id: "c-heater",
        chat_title: "Space heater",
        title: "Price check on the heater",
        state: "done",
        finished_at: new Date(Date.now() - 2 * HOUR).toISOString(),
      }),
    ],
    open: 12,
    max: 50,
    hidden: 1,
    ...over,
  };
}
