import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type ChatReminder,
  type WatchState,
  type WidgetCardState,
  api,
} from "../api/client";
import { ChatTasks, todayLine, useChatTasks, watchRowLine } from "./ChatTasks";
import { resetLiveWidgets } from "./views/liveWidget";

const NOW = Date.now();
const IN_2H = new Date(NOW + 2 * 3_600_000).toISOString();

function watch(over: Partial<WatchState> = {}): WatchState {
  return {
    id: "wa1",
    session_id: "s1",
    widget_id: "w1",
    name: "Airspace sweep",
    state: "watching",
    every_seconds: 120,
    expires_at: IN_2H,
    push_when: "a plane inside 10 nm",
    wake_when: "a plane inside 5 nm",
    hold: 1,
    digest: "d".repeat(64),
    code_changed: false,
    pushes_today: 1,
    wakes_today: 1,
    failing: false,
    last_error: null,
    last_run_at: new Date(NOW - 60_000).toISOString(),
    started_at: new Date(NOW - 3_600_000).toISOString(),
    next_run_at: new Date(NOW + 60_000).toISOString(),
    ...over,
  };
}

function widget(over: Partial<WidgetCardState> = {}): WidgetCardState {
  return {
    id: "w1",
    session_id: "s1",
    name: "Airspace sweep",
    approved: true,
    running: false,
    image_id: "img-1",
    as_of: new Date(NOW - 120_000).toISOString(),
    fetched_at: null,
    ran_at: null,
    ok_at: null,
    error: null,
    controls: [],
    values: {},
    ask: null,
    ...over,
  };
}

const TASK: ChatReminder = {
  id: "r1",
  message: "x",
  fire_at: new Date(NOW + 5 * 3_600_000).toISOString(),
  created_at: null,
  notified: false,
  kind: "task",
  title: "Check the launch result",
};

function Tab({ agent = "jerv", busy = false }: { agent?: string; busy?: boolean }) {
  const data = useChatTasks("s1", agent, true, busy);
  return (
    <>
      <output data-testid="count">{data.count}</output>
      <ChatTasks chatId="s1" data={data} ask={null} />
    </>
  );
}

beforeEach(() => resetLiveWidgets());
afterEach(() => vi.restoreAllMocks());

function stub(
  watches: WatchState[],
  widgets: WidgetCardState[],
  tasks: ChatReminder[] = [],
  max = 5,
) {
  return {
    watches: vi.spyOn(api, "chatWatches").mockResolvedValue(watches),
    widgets: vi.spyOn(api, "chatWidgets").mockResolvedValue({ widgets, max }),
    tasks: vi.spyOn(api, "listFutureTasks").mockResolvedValue(tasks),
  };
}

describe("the chat's Tasks tab", () => {
  it("groups Watching, Upcoming and Widgets, with the count of what runs on its own", async () => {
    const calls = stub(
      [watch()],
      [widget(), widget({ id: "w2", name: "Launch countdown" })],
      [TASK],
      4,
    );
    render(<Tab />);
    await screen.findByText("Check the launch result");
    // The list is read once as the tab mounts, not twice.
    expect(calls.tasks).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("count").textContent).toBe("2");
    const heads = [...document.querySelectorAll(".ct-gname")].map((h) => h.textContent);
    expect(heads).toEqual(["Watching", "Upcoming", "Widgets"]);
    // The cap is the box's, as the route reports it.
    expect(await screen.findByText("2 of 4")).toBeTruthy();
    expect(screen.getByText("1 push · 1 wake today")).toBeTruthy();
    expect(screen.getByText(/Data as of .* · watched/)).toBeTruthy();
    expect(screen.getByText(/The Tasks page lists watches from every chat/)).toBeTruthy();
  });

  it("pauses and resumes from the switch, and Stop takes a second tap", async () => {
    const calls = stub([watch()], [widget()]);
    const change = vi.spyOn(api, "changeWatch").mockResolvedValue(watch({ state: "paused" }));
    vi.spyOn(api, "widgetCard").mockResolvedValue(widget());
    render(<Tab />);
    const sw = await screen.findByRole("switch", { name: "Watch Airspace sweep" });
    expect(sw.getAttribute("aria-checked")).toBe("true");
    calls.watches.mockResolvedValue([watch({ state: "paused" })]);
    fireEvent.click(sw);
    await waitFor(() => expect(change).toHaveBeenCalledWith("wa1", "pause"));
    await waitFor(() =>
      expect(
        screen.getByRole("switch", { name: "Watch Airspace sweep" }).getAttribute("aria-checked"),
      ).toBe("false"),
    );
    expect(screen.getByText(/Paused · until .* · tap the switch to resume/)).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Watch Airspace sweep" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("wa1", "resume"));

    fireEvent.click(screen.getByRole("button", { name: "Stop Airspace sweep" }));
    expect(change).not.toHaveBeenCalledWith("wa1", "stop");
    calls.watches.mockResolvedValue([]);
    fireEvent.click(screen.getByRole("button", { name: "Tap again to stop Airspace sweep" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("wa1", "stop"));
    await waitFor(() => expect(screen.queryByRole("switch")).toBeNull());
  });

  it("shows the box's refusal on the row", async () => {
    stub([watch()], []);
    vi.spyOn(api, "changeWatch").mockRejectedValue(
      new ApiError(409, "This watch has ended or isn't running."),
    );
    vi.spyOn(api, "widgetCard").mockResolvedValue(widget());
    render(<Tab />);
    fireEvent.click(await screen.findByRole("switch", { name: "Watch Airspace sweep" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This watch has ended or isn't running.",
    );
  });

  it("shows a failing watch's last error and no switch on an ask", async () => {
    stub(
      [
        watch({ failing: true, last_error: "source near.json answered 503", pushes_today: 0 }),
        watch({ id: "wa2", name: "Countdown", state: "asking", wakes_today: 0, pushes_today: 0 }),
      ],
      [],
    );
    render(<Tab />);
    expect(await screen.findByText(/Failing, still trying: source near.json answered 503/));
    expect(screen.getAllByRole("switch")).toHaveLength(1);
    expect(screen.getByText("Waits for your OK on its card in the chat")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop Countdown" })).toBeTruthy();
  });

  it("runs a widget with no Dave turn and opens its controls in the sheet", async () => {
    const controls: WidgetCardState["controls"] = [
      { type: "button", label: "Zoom in", action: "zoom" },
    ];
    stub([], [widget({ controls })]);
    const run = vi
      .spyOn(api, "runWidget")
      .mockResolvedValue(widget({ controls, as_of: new Date(NOW).toISOString() }));
    render(<Tab />);
    fireEvent.click(await screen.findByRole("button", { name: "Run Airspace sweep" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("w1", null));
    fireEvent.click(screen.getByRole("button", { name: "Open Airspace sweep’s controls" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Zoom in" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("w1", "zoom"));
  });

  it("can't run a widget still waiting for its OK", async () => {
    stub([], [widget({ approved: false, image_id: null })]);
    render(<Tab />);
    const run = await screen.findByRole("button", { name: "Run Airspace sweep" });
    expect((run as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Waits for your OK on its card")).toBeTruthy();
  });

  it("reads nothing for a chat no agent but jerv works in", async () => {
    const calls = stub([watch()], [widget()]);
    render(<Tab agent="curator" />);
    expect(screen.getByText(/Nothing runs on its own here yet/)).toBeTruthy();
    expect(calls.watches).not.toHaveBeenCalled();
    expect(calls.tasks).not.toHaveBeenCalled();
  });

  it("reads again when a turn ends", async () => {
    const calls = stub([], []);
    const { rerender } = render(<Tab busy />);
    await waitFor(() => expect(calls.watches).toHaveBeenCalledTimes(1));
    calls.watches.mockResolvedValue([watch()]);
    rerender(<Tab busy={false} />);
    expect(await screen.findByRole("switch", { name: "Watch Airspace sweep" })).toBeTruthy();
    // The future tasks are read again too: the turn may have booked one.
    expect(calls.tasks).toHaveBeenCalledTimes(2);
  });
});

describe("its lines", () => {
  it("says how often, until when and when it last ran", () => {
    expect(watchRowLine(watch({ last_run_at: null }))).toMatch(
      /^Every 2 min · until .* · not run yet$/,
    );
    expect(watchRowLine(watch({ every_seconds: 60 }))).toMatch(/^Every minute · until .* · ran /);
    expect(watchRowLine(watch({ every_seconds: 90 }))).toMatch(/^Every 90 s/);
    const tomorrow = new Date(NOW + 30 * 3_600_000).toISOString();
    expect(watchRowLine(watch({ expires_at: tomorrow }))).toMatch(/until \w{3} /);
  });

  it("counts today's pushes and wakes", () => {
    expect(todayLine(watch({ pushes_today: 0, wakes_today: 0 }))).toBe("Nothing pushed today");
    expect(todayLine(watch({ pushes_today: 3, wakes_today: 2 }))).toBe("3 pushes · 2 wakes today");
  });
});
