import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type ChatReminder,
  type FutureTaskRow,
  type FutureTaskState,
  api,
} from "../api/client";
import { CoderAskContext } from "./CoderAskCard";
import { FutureTasksSection, UpcomingRows, cadence, useChatFutureTasks } from "./FutureTasks";
import { OpenChatContext } from "./openChat";
import { ShareModeContext } from "./shareMode";
import type { AgentSession, ViewPayload } from "./types";
import { ToolView } from "./views/registry";

const DAY = 86_400_000;
const AT = new Date(Date.now() + 3 * DAY);
AT.setHours(9, 0, 0, 0);
const FIRE = AT.toISOString();

const view = (data: Record<string, unknown>): ViewPayload =>
  ({ view: "future_task", surface: "inline", refs: [], data }) as unknown as ViewPayload;

const base = {
  session_id: "s1",
  task_id: "t1",
  title: "Check whether the blender refund posted",
  fire_at: FIRE,
  chat_open: 1,
  chat_max: 3,
};

function booking(over: Partial<FutureTaskState> = {}): FutureTaskState {
  return {
    id: "t1",
    state: "scheduled",
    title: base.title,
    note: "Open the order page for order 5521.",
    fire_at: FIRE,
    runs_left: 1,
    ...over,
  };
}

function sheetRow(): FutureTaskRow {
  return {
    id: "t1",
    series_id: null,
    session_id: "s1",
    chat_title: "Refund for the blender",
    agent: "jerv",
    domain: "general",
    title: base.title,
    note: "Open the order page for order 5521.",
    fire_at: FIRE,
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
  };
}

function nav() {
  return { open: vi.fn(), has: () => true, settings: vi.fn() };
}

function card(data: Record<string, unknown>, n = nav(), send = vi.fn()): ReactNode {
  return (
    <OpenChatContext.Provider value={n}>
      <CoderAskContext.Provider value={{ live: true, answer: undefined, send }}>
        <ToolView payload={view(data)} />
      </CoderAskContext.Provider>
    </OpenChatContext.Provider>
  );
}

afterEach(() => vi.restoreAllMocks());

describe("future_task card", () => {
  it("is a receipt with Edit and Cancel, and folds once canceled", async () => {
    vi.spyOn(api, "futureTask")
      .mockResolvedValueOnce(booking())
      .mockResolvedValueOnce(booking({ state: "canceled" }));
    const cancel = vi.spyOn(api, "cancelFutureTask").mockResolvedValue();
    const n = nav();
    render(card({ ...base, state: "scheduled" }, n));
    expect(screen.getByText("Future task set")).toBeTruthy();
    expect(screen.getByText("Scheduled")).toBeTruthy();
    expect(screen.getByText(/runs in this chat · one turn/)).toBeTruthy();
    expect(screen.getByText("Shows on Tasks under Upcoming.")).toBeTruthy();
    // No box-wide count reaches a chat's card.
    expect(document.body.textContent).not.toMatch(/of 50/);
    // Edit opens the Tasks page's detail sheet over the chat, read from the box (F4).
    const row = vi.spyOn(api, "futureTaskRow").mockResolvedValue(sheetRow());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(await screen.findByDisplayValue(base.title)).toBeTruthy();
    expect(row).toHaveBeenCalledWith("t1");
    expect(n.settings).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByText("Canceled")).toBeTruthy());
    expect(cancel).toHaveBeenCalledWith("s1", "t1");
  });

  it("says when its chat hides it from Tasks, as the box reads it", async () => {
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ listed: false }));
    render(card({ ...base, state: "scheduled" }));
    await waitFor(() => expect(screen.getByText(/Hidden from Tasks/)).toBeTruthy());
  });

  it("says a repeat's cadence, runs and last run, and ends it as a series", async () => {
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ every_minutes: 10080 }));
    const last = new Date(AT.getTime() + 14 * DAY).toISOString();
    render(
      card({
        ...base,
        state: "scheduled",
        every_minutes: 10080,
        times: 3,
        last_at: last,
        chat_open: 3,
      }),
    );
    expect(screen.getByText("Repeating task set")).toBeTruthy();
    expect(screen.getByText(/Every week · .* · 3 runs, last /)).toBeTruthy();
    expect(screen.getByText(/counts as one: 3 of 3 here/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel series" })).toBeTruthy();
  });

  it("asks with the whole note and folds to a receipt on Schedule it", async () => {
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ state: "asking" }));
    const approve = vi.spyOn(api, "approveFutureTask").mockResolvedValue(booking());
    render(
      card({
        ...base,
        state: "asking",
        note: "Open the order page for order 5521.",
        reason: "not_owner",
      }),
    );
    expect(screen.getByText("Needs your OK")).toBeTruthy();
    expect(screen.getByLabelText("Jerv’s note").textContent).toBe(
      "Open the order page for order 5521.",
    );
    expect(screen.getByText(/a turn you didn’t start/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Schedule it/ }));
    await waitFor(() => expect(screen.getByText("Scheduled")).toBeTruthy());
    expect(approve).toHaveBeenCalledWith("s1", "t1");
    expect(screen.queryByRole("button", { name: "Don’t" })).toBeNull();
  });

  it("picks another time and shows the box's refusal in its own words", async () => {
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ state: "asking" }));
    const approve = vi
      .spyOn(api, "approveFutureTask")
      .mockRejectedValueOnce(
        new ApiError(409, "This chat already holds 3 future tasks. Cancel one first."),
      )
      .mockResolvedValueOnce(booking());
    render(card({ ...base, state: "asking", reason: "ask_first" }));
    expect(screen.getByText(/This chat asks first/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pick another time" }));
    const input = screen.getByLabelText("New time") as HTMLInputElement;
    expect(input.value).toMatch(/T09:00$/);
    fireEvent.change(input, { target: { value: "2027-01-05T10:30" } });
    fireEvent.click(screen.getByRole("button", { name: /Schedule it/ }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toMatch(/already holds 3/));
    expect(approve.mock.calls[0]?.[2]).toBe(new Date("2027-01-05T10:30").toISOString());
    fireEvent.click(screen.getByRole("button", { name: /Schedule it/ }));
    await waitFor(() => expect(screen.getByText("Scheduled")).toBeTruthy());
  });

  it("declines on Don't", async () => {
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ state: "asking" }));
    const decline = vi
      .spyOn(api, "declineFutureTask")
      .mockResolvedValue(booking({ state: "declined" }));
    render(card({ ...base, state: "asking" }));
    fireEvent.click(screen.getByRole("button", { name: "Don’t" }));
    await waitFor(() => expect(screen.getByText(/you said Don’t/)).toBeTruthy());
    expect(decline).toHaveBeenCalledWith("s1", "t1");
  });

  it("reads Expired once its time passed, from the box or the clock", async () => {
    vi.spyOn(api, "futureTask").mockRejectedValue(new Error("offline"));
    const past = new Date(Date.now() - 60_000).toISOString();
    const { unmount } = render(card({ ...base, state: "asking", fire_at: past }));
    expect(screen.getByText("Expired")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Schedule it/ })).toBeNull();
    unmount();
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ state: "expired" }));
    render(card({ ...base, state: "asking" }));
    await waitFor(() => expect(screen.getByText(/passed before you answered/)).toBeTruthy());
  });

  it("names the limit on a refusal and offers the way forward", () => {
    const n = nav();
    const send = vi.fn();
    render(card({ ...base, task_id: undefined, state: "refused", limit: "chat" }, n, send));
    expect(screen.getByText("Not scheduled")).toBeTruthy();
    expect(screen.getByText("3 of 3 in this chat")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "See this chat’s 3" }));
    expect(n.settings).toHaveBeenCalled();
    const day = AT.toLocaleDateString([], { weekday: "short" });
    fireEvent.click(screen.getByRole("button", { name: `Just remind me ${day}` }));
    expect(send.mock.calls[0]?.[0]).toMatch(/^Just set a plain reminder for /);
  });

  it("points a refusal at the chat's Tasks tab where the list now lives", () => {
    const n = { ...nav(), tasks: vi.fn() };
    render(card({ ...base, task_id: undefined, state: "refused", limit: "ask" }, n));
    fireEvent.click(screen.getByRole("button", { name: "See this chat’s tasks" }));
    expect(n.tasks).toHaveBeenCalled();
    expect(n.settings).not.toHaveBeenCalled();
  });

  it("is withheld on a share page", () => {
    render(
      <ShareModeContext.Provider value={true}>
        <ToolView payload={view({ ...base, state: "scheduled" })} />
      </ShareModeContext.Provider>,
    );
    expect(screen.getByText("Future task not included in shared chats")).toBeTruthy();
  });

  it("words a cadence", () => {
    expect(cadence(60)).toBe("Every hour");
    expect(cadence(180)).toBe("Every 3 hours");
    expect(cadence(1440)).toBe("Every day");
    expect(cadence(20160)).toBe("Every 2 weeks");
    expect(cadence(90)).toBe("Every 90 min");
  });
});

const CHAT: AgentSession = {
  id: "s1",
  title: "Quorra’s science fair",
  status: "active",
  agent: "jerv",
  domain_scopes: [],
  subject_ids: [],
  created_at: "2026-12-14T00:00:00Z",
  last_active_at: "2026-12-21T01:00:00Z",
};

function row(over: Partial<ChatReminder>): ChatReminder {
  return {
    id: "r1",
    message: "x",
    fire_at: FIRE,
    created_at: null,
    notified: false,
    kind: "task",
    title: "Poster checklist for the science fair",
    ...over,
  };
}

describe("Settings: Future tasks", () => {
  /** The section is one row; its list and picks sit in the sheet the row opens. */
  async function openRow() {
    const rows = await screen.findAllByRole("button", { name: /^Future tasks/ });
    fireEvent.click(rows[0] as HTMLElement);
  }

  it("names the pick on its row, with how many are set, in the accent off the default", async () => {
    vi.spyOn(api, "listFutureTasks").mockResolvedValue([row({})]);
    render(
      <FutureTasksSection chat={{ ...CHAT, future_tasks_policy: "ask" }} setPolicy={vi.fn()} />,
    );
    const line = await screen.findByRole("button", { name: /^Future tasks/ });
    await waitFor(() => expect(line).toHaveTextContent("1 set · Asks first"));
    expect(line.querySelector(".cp-line-v")).toHaveClass("changed");
  });

  it("points to the Tasks tab for the list, with the count line", async () => {
    vi.spyOn(api, "listFutureTasks").mockResolvedValue([row({}), row({ id: "r2" })]);
    render(<FutureTasksSection chat={CHAT} setPolicy={vi.fn()} />);
    await openRow();
    await waitFor(() => expect(screen.getByText(/2 of 3 this chat can hold/)).toBeTruthy());
    expect(screen.getByText(/listed, with Cancel, on this chat’s Tasks tab/)).toBeTruthy();
    expect(screen.queryByText("Poster checklist for the science fair")).toBeNull();
  });
});

/** The Tasks tab's Upcoming group as the tab mounts it: the chat's list and its rows. */
function Upcoming({ chatId = "s1" }: { chatId?: string }): ReactNode {
  const { rows } = useChatFutureTasks(chatId, true);
  return rows ? <UpcomingRows chatId={chatId} rows={rows} /> : null;
}

describe("Tasks tab: Upcoming", () => {
  it("lists this chat's future tasks, and Cancel takes a second tap", async () => {
    const list = vi
      .spyOn(api, "listFutureTasks")
      .mockResolvedValueOnce([
        row({}),
        row({
          id: "r2",
          title: "Swim sign-ups",
          every_minutes: 20160,
          repeat_index: 2,
          repeat_count: 6,
        }),
      ])
      .mockResolvedValueOnce([row({ id: "r2", title: "Swim sign-ups" })]);
    const cancel = vi.spyOn(api, "cancelFutureTask").mockResolvedValue();
    render(<Upcoming />);
    await waitFor(() =>
      expect(screen.getByText("Poster checklist for the science fair")).toBeTruthy(),
    );
    expect(screen.getByText(/Every 2 weeks · 4 of 6 left/)).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Cancel Poster checklist for the science fair" }),
    );
    expect(cancel).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Tap again to cancel Poster checklist for the science fair",
      }),
    );
    await waitFor(() =>
      expect(screen.queryByText("Poster checklist for the science fair")).toBeNull(),
    );
    expect(cancel).toHaveBeenCalledWith("s1", "r1");
    expect(list).toHaveBeenCalledWith("s1");
  });

  it("disarms a first tap after a moment", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.spyOn(api, "listFutureTasks").mockResolvedValue([row({})]);
      const cancel = vi.spyOn(api, "cancelFutureTask").mockResolvedValue();
      render(<Upcoming />);
      const x = await screen.findByRole("button", {
        name: "Cancel Poster checklist for the science fair",
      });
      fireEvent.click(x);
      expect(x.textContent).toBe("Tap again");
      await vi.advanceTimersByTimeAsync(3000);
      await waitFor(() => expect(x.textContent).toBe("Cancel"));
      fireEvent.click(x);
      expect(cancel).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("disables cancel while one is on its way, and shows a refusal", async () => {
    vi.spyOn(api, "listFutureTasks").mockResolvedValue([row({})]);
    let fail = (_: unknown) => {};
    const cancel = vi.spyOn(api, "cancelFutureTask").mockImplementation(
      () =>
        new Promise<void>((_, no) => {
          fail = no;
        }),
    );
    render(<Upcoming />);
    const x = await screen.findByRole("button", {
      name: "Cancel Poster checklist for the science fair",
    });
    fireEvent.click(x);
    fireEvent.click(x);
    await waitFor(() => expect((x as HTMLButtonElement).disabled).toBe(true));
    fireEvent.click(x);
    expect(cancel).toHaveBeenCalledTimes(1);
    fail(new ApiError(409, "It already ran."));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("It already ran."));
    expect((x as HTMLButtonElement).disabled).toBe(false);
  });

  it("reads its list again when a card in the same chat answers", async () => {
    const list = vi
      .spyOn(api, "listFutureTasks")
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([])
      .mockResolvedValue([row({})]);
    vi.spyOn(api, "futureTask").mockResolvedValue(booking({ state: "asking" }));
    vi.spyOn(api, "approveFutureTask").mockResolvedValue(booking());
    render(
      <>
        {card({ ...base, state: "asking", note: "n" })}
        <Upcoming />
        <Upcoming chatId="s2" />
      </>,
    );
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole("button", { name: /Schedule it/ }));
    await waitFor(() =>
      expect(screen.getByText("Poster checklist for the science fair")).toBeTruthy(),
    );
    // Only this chat's list asked again.
    expect(list.mock.calls.map((c) => c[0])).toEqual(["s1", "s2", "s1"]);
  });
});

describe("Settings: Future tasks, its picks", () => {
  async function openRow() {
    const rows = await screen.findAllByRole("button", { name: /^Future tasks/ });
    fireEvent.click(rows[0] as HTMLElement);
  }

  it("writes the policy and the Tasks switch through setPolicy", async () => {
    vi.spyOn(api, "listFutureTasks").mockResolvedValue([]);
    const setPolicy = vi.fn();
    render(<FutureTasksSection chat={CHAT} setPolicy={setPolicy} />);
    await openRow();
    await waitFor(() => expect(screen.getByText(/0 of 3/)).toBeTruthy());
    const pick = screen.getByRole("group", { name: "Jerv can schedule work here" });
    expect(pick.classList.contains("pick-one")).toBe(true);
    expect(screen.getByRole("button", { name: "Yes" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Ask first" }));
    expect(setPolicy).toHaveBeenCalledWith("s1", { future_tasks_policy: "ask" });
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    expect(setPolicy).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("switch", { name: "Show on the Tasks page" }));
    expect(setPolicy).toHaveBeenCalledWith("s1", { future_tasks_listed: false });
  });

  it("shows only for Research and Brain chats", () => {
    const list = vi.spyOn(api, "listFutureTasks").mockResolvedValue([]);
    const { container } = render(
      <FutureTasksSection chat={{ ...CHAT, agent: "teacher" }} setPolicy={vi.fn()} />,
    );
    expect(container.textContent).toBe("");
    expect(list).not.toHaveBeenCalled();
  });
});
