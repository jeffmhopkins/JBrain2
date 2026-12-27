import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type ChatReminder,
  type WatchState,
  type WidgetCardState,
  api,
} from "../api/client";
import type { WatchState as Watch } from "../api/client";
import { ChatTasks, useChatTasks } from "./ChatTasks";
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

function Tab({
  agent = "jerv",
  busy = false,
  onJump,
}: {
  agent?: string;
  busy?: boolean;
  onJump?: (w: Watch) => void;
}) {
  const data = useChatTasks("s1", agent, true, busy);
  return (
    <>
      <output data-testid="count">{data.count}</output>
      <ChatTasks chatId="s1" data={data} ask={null} onJump={onJump} />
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
  it("groups Watching, Upcoming and the widgets no watch runs, each watched one once", async () => {
    const calls = stub(
      [watch({ title: "Where's the ISS" })],
      [widget(), widget({ id: "w2", name: "launch-countdown", title: "Launch countdown" })],
      [TASK],
      4,
    );
    render(<Tab onJump={() => undefined} />);
    await screen.findByText("Check the launch result");
    // The list is read once as the tab mounts, not twice.
    expect(calls.tasks).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("count").textContent).toBe("2");
    const heads = [...document.querySelectorAll(".ct-gname")].map((h) => h.textContent);
    expect(heads).toEqual(["Watching", "Upcoming", "Widgets not watched"]);
    // The watched widget is its watch's card, not also a widget row.
    expect(screen.queryByRole("button", { name: "Run Airspace sweep" })).toBeNull();
    expect(screen.getByRole("button", { name: "Run Launch countdown" })).toBeTruthy();
    // The card: its title (not the slug), cadence, what it watches, news and time bar.
    expect(screen.getByText("Where's the ISS")).toBeTruthy();
    expect(screen.getByText("Every 2 min")).toBeTruthy();
    expect(screen.getByText("a plane inside 10 nm")).toBeTruthy();
    expect(screen.getByText(/^Checked .* · nothing pushed yet$/)).toBeTruthy();
    expect(screen.getByText(/^Started /)).toBeTruthy();
    expect(screen.getByText(/^1h \d+m left$/)).toBeTruthy();
    expect(screen.getByText(/Tap a watch to jump to where you set it up in the chat/)).toBeTruthy();
  });

  it("names the widgets group plainly, with the cap, when nothing is watched", async () => {
    stub([], [widget()], [], 4);
    render(<Tab />);
    expect(await screen.findByText("1 of 4")).toBeTruthy();
    const heads = [...document.querySelectorAll(".ct-gname")].map((h) => h.textContent);
    expect(heads).toEqual(["Widgets"]);
    expect(screen.queryByText(/Tap a watch/)).toBeNull();
  });

  it("says the newest push in amber, a failure in red with the last good run, and a pause", async () => {
    const at = new Date(NOW - 10 * 60_000).toISOString();
    stub(
      [
        watch({
          last_push_at: at,
          last_push_line: "N100DZ 4.1 nm from the pad",
          pushed_today: true,
        }),
        watch({
          id: "wa2",
          name: "buoy-waves",
          failing: true,
          last_error: "the feed answered 503",
          last_ok_at: at,
        }),
        watch({ id: "wa3", name: "launch", state: "paused", paused_at: at }),
      ],
      [],
    );
    render(<Tab />);
    const pushed = await screen.findByText(/^Pushed .*: N100DZ 4.1 nm from the pad$/);
    expect(pushed.className).toContain("amb");
    const failing = screen.getByText(/^Failing: the feed answered 503 · last good /);
    expect(failing.className).toContain("bad");
    expect(screen.getByText(/^Paused at /)).toBeTruthy();
    expect(screen.getByText("Paused")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Resume Launch" })).toBeTruthy();
  });

  it("pauses and resumes side by side with Stop, and Stop takes a second tap", async () => {
    const calls = stub([watch()], [widget()]);
    const change = vi.spyOn(api, "changeWatch").mockResolvedValue(watch({ state: "paused" }));
    vi.spyOn(api, "widgetCard").mockResolvedValue(widget());
    const jump = vi.fn();
    render(<Tab onJump={jump} />);
    const pause = await screen.findByRole("button", { name: "Pause Airspace sweep" });
    await waitFor(() => expect(calls.watches.mock.calls.length).toBeGreaterThan(0));
    calls.watches.mockResolvedValue([watch({ state: "paused" })]);
    fireEvent.click(pause);
    await waitFor(() => expect(change).toHaveBeenCalledWith("wa1", "pause"));
    fireEvent.click(await screen.findByRole("button", { name: "Resume Airspace sweep" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("wa1", "resume"));

    fireEvent.click(screen.getByRole("button", { name: "Stop Airspace sweep" }));
    expect(change).not.toHaveBeenCalledWith("wa1", "stop");
    calls.watches.mockResolvedValue([]);
    fireEvent.click(screen.getByRole("button", { name: "Tap again to stop Airspace sweep" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("wa1", "stop"));
    await waitFor(() => expect(screen.queryByRole("button", { name: /Stop Airspace/ })).toBeNull());
    // Its buttons never also jump to the chat.
    expect(jump).not.toHaveBeenCalled();
  });

  it("jumps to the chat from a tap on the card or its title", async () => {
    stub([watch()], []);
    const jump = vi.fn();
    render(<Tab onJump={jump} />);
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Airspace sweep: open the chat where you set this watch",
      }),
    );
    expect(jump).toHaveBeenCalledTimes(1);
    expect(jump.mock.calls[0]?.[0].id).toBe("wa1");
    fireEvent.click(screen.getByText("a plane inside 10 nm"));
    expect(jump).toHaveBeenCalledTimes(2);
  });

  it("shows the box's refusal on the row", async () => {
    stub([watch()], []);
    vi.spyOn(api, "changeWatch").mockRejectedValue(
      new ApiError(409, "This watch has ended or isn't running."),
    );
    vi.spyOn(api, "widgetCard").mockResolvedValue(widget());
    render(<Tab />);
    fireEvent.click(await screen.findByRole("button", { name: "Pause Airspace sweep" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This watch has ended or isn't running.",
    );
  });

  it("has no Pause on an ask, only Stop", async () => {
    stub([watch({ id: "wa2", name: "Countdown", state: "asking" })], []);
    render(<Tab />);
    expect(await screen.findByText("Waits for your OK on its card in the chat")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Pause/ })).toBeNull();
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

  it("adds a widget from the library through the C sheet, even with none here yet", async () => {
    const calls = stub([], []);
    vi.spyOn(api, "widgetLibrary").mockResolvedValue({
      items: [
        {
          id: "lib-1",
          name: "wheres-the-iss",
          title: "Where's the ISS",
          description: "The station on a map.",
          topic: "Space",
          domain: "general",
          hosts: ["api.wheretheiss.at"],
          sources: 1,
          files: [],
          inputs: 0,
          buttons: 0,
          alert: false,
          has_preview: false,
          used_in: 0,
          created_at: "2026-12-27T18:00:00Z",
          updated_at: "2026-12-27T18:00:00Z",
        },
      ],
      topics: ["Space"],
      max: 200,
    });
    const add = vi.spyOn(api, "addFromLibrary").mockResolvedValue({
      widget_id: "w9",
      session_id: "s1",
      name: "wheres-the-iss",
      title: "Where's the ISS",
      ran: true,
      error: null,
    });
    render(<Tab />);
    await waitFor(() => expect(calls.widgets).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Add from library" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add Where's the ISS" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("lib-1", "s1"));
    expect(await screen.findByText(/Its card is in the chat/)).toBeTruthy();
    // The tab reads its widgets again, so the new one shows.
    await waitFor(() => expect(calls.widgets).toHaveBeenCalledTimes(2));
  });

  it("reads nothing for a chat no agent but jerv works in", async () => {
    const calls = stub([watch()], [widget()]);
    render(<Tab agent="curator" />);
    expect(screen.getByText(/Nothing runs on its own here yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add from library" })).toBeNull();
    expect(calls.watches).not.toHaveBeenCalled();
    expect(calls.tasks).not.toHaveBeenCalled();
  });

  it("reads again when a turn ends", async () => {
    const calls = stub([], []);
    const { rerender } = render(<Tab busy />);
    await waitFor(() => expect(calls.watches).toHaveBeenCalledTimes(1));
    calls.watches.mockResolvedValue([watch()]);
    rerender(<Tab busy={false} />);
    expect(await screen.findByRole("button", { name: "Pause Airspace sweep" })).toBeTruthy();
    // The future tasks are read again too: the turn may have booked one.
    expect(calls.tasks).toHaveBeenCalledTimes(2);
  });
});
