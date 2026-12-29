import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { pendingWatchJump } from "../agent/watchJump";
import {
  type BoxWatch,
  type FutureTaskBoard,
  type Task,
  type TaskGroup,
  type TaskRun,
  api,
} from "../api/client";
import { ftBoard } from "../tasks/ftTestData";
import { TasksScreen } from "./TasksScreen";

// Edit task is summary rows (layout B); each opens a sheet holding that setting's controls.
function openRow(title: string): void {
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${title}`) }));
}

const FUTURE = new Date(Date.now() + 3600_000).toISOString();

// The latest run the server embeds on the task — drives the always-visible band.
const LATEST_T1: TaskRun = {
  id: "lr1",
  task_id: "t1",
  session_id: "sess-latest",
  status: "done",
  trigger: "schedule",
  summary: "Daily Action Brief — 3 items need a reply",
  error: null,
  step_count: 7,
  cost_tokens: 200,
  started_at: new Date(Date.now() - 300_000).toISOString(),
  ended_at: new Date(Date.now() - 240_000).toISOString(),
};

const GROUPS: TaskGroup[] = [{ id: "g-money", name: "Money", position: 0 }];

// A grouped task and an ungrouped one, so both the group header and the trailing
// "Ungrouped" bucket render.
const GROUPED: Task = {
  id: "t1",
  group_id: "g-money",
  position: 0,
  name: "Morning brief",
  prompt: "Give me the news.",
  agent: "jerv",
  domain_scopes: [],
  schedule_kind: "repeat",
  schedule_freq: "weekdays",
  schedule_days: [],
  schedule_time: "07:00",
  run_at: null,
  timezone: "UTC",
  enabled: true,
  notify_push: true,
  home_card: true,
  command_word: null,
  command_callsign: null,
  command_days: [],
  command_from: null,
  command_until: null,
  command_once: false,
  command_counter: 0,
  command_failures: 0,
  command_locked: false,
  command_last_at: null,
  next_run_at: FUTURE,
  last_run_at: LATEST_T1.started_at,
  latest_run: LATEST_T1,
  running: false,
};

const UNGROUPED_TASK: Task = {
  ...GROUPED,
  id: "t2",
  group_id: null,
  name: "Ad hoc digest",
  schedule_kind: "on_demand",
  schedule_freq: null,
  next_run_at: null,
  last_run_at: null,
  latest_run: null, // never run → inert placeholder band
};

// An older run, distinct from the embedded latest, returned when a card expands.
const RUN: TaskRun = {
  id: "r1",
  task_id: "t1",
  session_id: "s1",
  status: "done",
  trigger: "schedule",
  summary: "Five bullets on overnight news.",
  error: null,
  step_count: 4,
  cost_tokens: 100,
  started_at: new Date(Date.now() - 7200_000).toISOString(),
  ended_at: new Date(Date.now() - 7100_000).toISOString(),
};

function mount(
  tasks: Task[] = [GROUPED, UNGROUPED_TASK],
  groups: TaskGroup[] = GROUPS,
  board: FutureTaskBoard | null = null,
  watches: BoxWatch[] = [],
) {
  vi.spyOn(api, "tasks").mockResolvedValue(tasks);
  const box = vi.spyOn(api, "boxWatches").mockResolvedValue({ watches, max: 10 });
  vi.spyOn(api, "taskGroups").mockResolvedValue(groups);
  if (board) vi.spyOn(api, "futureTaskBoard").mockResolvedValue(board);
  else vi.spyOn(api, "futureTaskBoard").mockRejectedValue(new Error("offline"));
  vi.spyOn(api, "taskRuns").mockResolvedValue([RUN]);
  vi.spyOn(api, "taskAttachments").mockResolvedValue([]);
  if (!vi.isMockFunction(api.lanDevices)) {
    vi.spyOn(api, "lanDevices").mockResolvedValue({
      now: new Date().toISOString(),
      range: "7d",
      devices: [],
      watch: null,
    });
  }
  const onClose = vi.fn();
  const onOpenSession = vi.fn();
  const { unmount } = render(<TasksScreen onClose={onClose} onOpenSession={onOpenSession} />);
  return { onClose, onOpenSession, unmount, box };
}

describe("TasksScreen", () => {
  beforeEach(() => localStorage.clear()); // per-task "viewed" markers are device-local

  it("renders custom group headers and a trailing Ungrouped bucket", async () => {
    mount();
    expect(await screen.findByText("Morning brief")).toBeInTheDocument();
    // The group the owner named + the system Ungrouped catch-all, both as headers.
    expect(screen.getByRole("heading", { name: "Money" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Ungrouped" })).toBeInTheDocument();
    expect(screen.getByText("Ad hoc digest")).toBeInTheDocument();
  });

  it("collapses a category from its header and folds away its cards", async () => {
    mount();
    await screen.findByText("Morning brief");
    // Collapsing Money hides its task but leaves the other category alone.
    fireEvent.click(screen.getByRole("button", { name: "Collapse Money" }));
    expect(screen.queryByText("Morning brief")).not.toBeInTheDocument();
    expect(screen.getByText("Ad hoc digest")).toBeInTheDocument();
    // The header stays, now offering to expand again.
    fireEvent.click(screen.getByRole("button", { name: "Expand Money" }));
    expect(screen.getByText("Morning brief")).toBeInTheDocument();
  });

  it("persists a collapsed category across a remount", async () => {
    const first = mount();
    await screen.findByText("Morning brief");
    fireEvent.click(screen.getByRole("button", { name: "Collapse Money" }));
    expect(screen.queryByText("Morning brief")).not.toBeInTheDocument();
    first.unmount();

    // A fresh screen reads the device-local marker and comes up folded.
    render(<TasksScreen onClose={vi.fn()} onOpenSession={vi.fn()} />);
    await screen.findByText("Ad hoc digest");
    expect(screen.queryByText("Morning brief")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Expand Money" })).toBeInTheDocument();
  });

  it("filters to one group via the chip row", async () => {
    mount();
    await screen.findByText("Morning brief");
    fireEvent.click(screen.getByRole("tab", { name: /^Money/ }));
    // Only the Money task remains; the ungrouped one is filtered out.
    expect(screen.getByText("Morning brief")).toBeInTheDocument();
    expect(screen.queryByText("Ad hoc digest")).not.toBeInTheDocument();
  });

  it("moves a task to another group through the ⋯ sheet", async () => {
    const reorder = vi.spyOn(api, "reorderTasks").mockResolvedValue([]);
    mount();
    await screen.findByText("Ad hoc digest");
    // Open the ungrouped task's move sheet and file it into Money.
    fireEvent.click(screen.getByRole("button", { name: "Move Ad hoc digest to a group" }));
    const sheet = await screen.findByRole("dialog", { name: "Move task" });
    fireEvent.click(within(sheet).getByRole("button", { name: /Money/ }));
    await waitFor(() => expect(reorder).toHaveBeenCalled());
    // Destination bucket is Money, and the moved id is appended to its ordered list.
    expect(reorder).toHaveBeenCalledWith("g-money", ["t1", "t2"]);
  });

  it("creates a group from the move sheet and files the task into it", async () => {
    const createGroup = vi
      .spyOn(api, "createTaskGroup")
      .mockResolvedValue({ id: "g-new", name: "Errands", position: 1 });
    const reorder = vi.spyOn(api, "reorderTasks").mockResolvedValue([]);
    mount();
    await screen.findByText("Ad hoc digest");
    fireEvent.click(screen.getByRole("button", { name: "Move Ad hoc digest to a group" }));
    const sheet = await screen.findByRole("dialog", { name: "Move task" });
    fireEvent.click(within(sheet).getByRole("button", { name: "New group…" }));
    fireEvent.change(within(sheet).getByLabelText("New group name"), {
      target: { value: "Errands" },
    });
    fireEvent.click(within(sheet).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(createGroup).toHaveBeenCalledWith("Errands"));
    await waitFor(() => expect(reorder).toHaveBeenCalledWith("g-new", ["t2"]));
  });

  it("reorders a task within its group via the keyboard grip", async () => {
    const reorder = vi.spyOn(api, "reorderTasks").mockResolvedValue([]);
    // Two tasks in the same group so there is something to reorder.
    const a = { ...GROUPED, id: "t1", name: "Alpha", position: 0 };
    const b = { ...GROUPED, id: "t3", name: "Beta", position: 1 };
    mount([a, b]);
    await screen.findByText("Alpha");
    fireEvent.click(screen.getByRole("button", { name: "Organize groups and order" }));
    // Nudge Alpha down past Beta with the arrow key on its grip handle.
    fireEvent.keyDown(screen.getByRole("button", { name: /Reorder Alpha/ }), {
      key: "ArrowDown",
    });
    await waitFor(() => expect(reorder).toHaveBeenCalledWith("g-money", ["t3", "t1"]));
  });

  it("renames a group inline in organize mode", async () => {
    const rename = vi
      .spyOn(api, "renameTaskGroup")
      .mockResolvedValue({ id: "g-money", name: "Finance", position: 0 });
    mount();
    await screen.findByText("Morning brief");
    fireEvent.click(screen.getByRole("button", { name: "Organize groups and order" }));
    fireEvent.click(screen.getByRole("button", { name: "Rename Money" }));
    const input = screen.getByLabelText("Rename group");
    fireEvent.change(input, { target: { value: "Finance" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(rename).toHaveBeenCalledWith("g-money", "Finance"));
  });

  it("deletes a group behind a tap-again confirm", async () => {
    const del = vi.spyOn(api, "deleteTaskGroup").mockResolvedValue(undefined);
    mount();
    await screen.findByText("Morning brief");
    fireEvent.click(screen.getByRole("button", { name: "Organize groups and order" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete Money" }));
    // First tap arms; nothing deleted yet.
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete Money" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("g-money"));
  });

  it("toggles a task through the optimistic enable endpoint", async () => {
    const setEnabled = vi.spyOn(api, "setTaskEnabled").mockResolvedValue({
      ...GROUPED,
      enabled: false,
    });
    mount();
    const sw = await screen.findByLabelText("Pause Morning brief");
    fireEvent.click(sw);
    await waitFor(() => expect(setEnabled).toHaveBeenCalledWith("t1", false));
  });

  it("loads recent runs when a card is expanded", async () => {
    mount();
    fireEvent.click(await screen.findByText("Morning brief"));
    expect(await screen.findByText("Five bullets on overnight news.")).toBeInTheDocument();
    expect(api.taskRuns).toHaveBeenCalledWith("t1");
  });

  it("shows the latest result on the collapsed card and opens its session in one tap", async () => {
    const { onOpenSession } = mount();
    const band = await screen.findByRole("button", {
      name: /Open latest session/,
    });
    expect(screen.getByText("Daily Action Brief — 3 items need a reply")).toBeInTheDocument();
    fireEvent.click(band);
    expect(onOpenSession).toHaveBeenCalledWith("sess-latest", "jerv");
  });

  it("hides the band once its latest session is opened (no unviewed result left)", async () => {
    mount();
    const band = await screen.findByRole("button", {
      name: /Open latest session/,
    });
    expect(screen.getByText("NEW")).toBeInTheDocument();
    fireEvent.click(band);
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Open latest session/ })).not.toBeInTheDocument(),
    );
    expect(screen.queryByText("NEW")).not.toBeInTheDocument();
    expect(screen.queryByText("Daily Action Brief — 3 items need a reply")).not.toBeInTheDocument();
  });

  it("persists the viewed marker so the band stays hidden after a remount", async () => {
    vi.spyOn(api, "tasks").mockResolvedValue([GROUPED, UNGROUPED_TASK]);
    vi.spyOn(api, "taskGroups").mockResolvedValue(GROUPS);
    vi.spyOn(api, "taskRuns").mockResolvedValue([RUN]);
    function Harness() {
      const [open, setOpen] = useState(true);
      return open ? (
        <TasksScreen onClose={vi.fn()} onOpenSession={() => setOpen(false)} />
      ) : (
        <span>chat</span>
      );
    }
    const { unmount } = render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /Open latest session/ }));
    await screen.findByText("chat"); // the screen unmounted, just like the live handoff
    unmount();

    render(<TasksScreen onClose={vi.fn()} onOpenSession={vi.fn()} />);
    await screen.findByText("Morning brief");
    expect(screen.queryByRole("button", { name: /Open latest session/ })).not.toBeInTheDocument();
    expect(screen.queryByText("NEW")).not.toBeInTheDocument();
  });

  it("shows an inert placeholder band for a task that has never run", async () => {
    mount();
    await screen.findByText("Ad hoc digest");
    expect(screen.getByText("No runs yet")).toBeInTheDocument();
  });

  it("runs a task now", async () => {
    const runTask = vi.spyOn(api, "runTask").mockResolvedValue(RUN);
    mount();
    fireEvent.click(await screen.findByText("Morning brief")); // expand to reveal Run now
    fireEvent.click(await screen.findByText("Run now"));
    await waitFor(() => expect(runTask).toHaveBeenCalledWith("t1"));
  });

  it("offers Stop for a scheduled run that is still going, and stops it", async () => {
    const stopTask = vi.spyOn(api, "stopTask").mockResolvedValue();
    const running: Task = { ...GROUPED, running: true };
    mount([running, UNGROUPED_TASK]);
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await waitFor(() => expect(stopTask).toHaveBeenCalledWith("t1"));
  });

  it("offers no Stop when nothing is running", async () => {
    mount();
    fireEvent.click(await screen.findByText("Morning brief"));
    await screen.findByText("Run now");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("creates a task from the editor", async () => {
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(GROUPED);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const prompt = await screen.findByPlaceholderText("Tell the agent what to do on each run…");
    fireEvent.change(prompt, { target: { value: "Summarize my week." } });
    fireEvent.click(screen.getByText("Save task"));
    await waitFor(() => expect(createTask).toHaveBeenCalled());
    expect(createTask.mock.calls[0]?.[0].prompt).toBe("Summarize my week.");
  });

  it("creates an Archivist task (Gmail organizer, no scope dial)", async () => {
    const createTask = vi
      .spyOn(api, "createTask")
      .mockResolvedValue({ ...GROUPED, agent: "archivist" });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const prompt = await screen.findByPlaceholderText("Tell the agent what to do on each run…");
    fireEvent.change(prompt, {
      target: { value: "Label everything from chase.com." },
    });
    openRow("Agent");
    fireEvent.click(screen.getByRole("button", { name: /Archivist/ }));
    fireEvent.click(screen.getByText("Save task"));
    await waitFor(() => expect(createTask).toHaveBeenCalled());
    expect(createTask.mock.calls[0]?.[0].agent).toBe("archivist");
    expect(createTask.mock.calls[0]?.[0].domain_scopes).toEqual([]);
  });

  it("creates a jmolt observer task (read-only lens on jmolt)", async () => {
    const createTask = vi
      .spyOn(api, "createTask")
      .mockResolvedValue({ ...GROUPED, agent: "jmolt_observer" });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const prompt = await screen.findByPlaceholderText("Tell the agent what to do on each run…");
    fireEvent.change(prompt, {
      target: {
        value: "Review last night and compare what jmolt did to what it planned.",
      },
    });
    openRow("Agent");
    fireEvent.click(screen.getByRole("button", { name: /jmolt observer/ }));
    fireEvent.click(screen.getByText("Save task"));
    await waitFor(() => expect(createTask).toHaveBeenCalled());
    expect(createTask.mock.calls[0]?.[0].agent).toBe("jmolt_observer");
  });

  it("opens the session an older run produced from the expanded history", async () => {
    const { onOpenSession } = mount();
    fireEvent.click(await screen.findByText("Morning brief")); // expand to reveal runs
    fireEvent.click(await screen.findByRole("button", { name: /^Open session/ }));
    expect(onOpenSession).toHaveBeenCalledWith("s1", "jerv");
  });

  it("returns to the launcher via the back control", async () => {
    const { onClose } = mount();
    await screen.findByText("Morning brief");
    fireEvent.click(screen.getByLabelText("Back to launcher"));
    expect(onClose).toHaveBeenCalled();
  });
  // ---- what a task may do without asking, and its tools (layout B sheets) ----

  const TVS = {
    tvs: [
      { id: "kitchen", name: "Kitchen", model: null, state: "idle", why: "", castable: true },
      { id: "living", name: "Living room", model: null, state: "off", why: "", castable: true },
    ],
  } as unknown as Awaited<ReturnType<typeof api.castTvs>>;

  it("lets a jerv task cast to the TVs picked, and switch tool groups off and on", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(GROUPED);
    mount();
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Nothing, asks first",
    );

    openRow("Without asking");
    fireEvent.click(await screen.findByRole("button", { name: "Kitchen" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Casts to Kitchen",
    );

    // Your own data is a task's standing permission, off until switched on in Without asking
    // (owner, 2026-12-27), and never among the Tools.
    openRow("Without asking");
    const health = screen.getByRole("switch", { name: "Health statistics" });
    const location = screen.getByRole("switch", { name: "My location history" });
    expect(health).toHaveAttribute("aria-checked", "false");
    expect(location).toHaveAttribute("aria-checked", "false");
    fireEvent.click(health);
    fireEvent.click(location);
    expect(screen.getByText(/can reach a web search/)).toBeInTheDocument();
    // The food log is on by default, and covered while health statistics are on.
    const food = screen.getByRole("switch", { name: "Food log" });
    expect(food).toHaveAttribute("aria-checked", "true");
    expect(food).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Casts to Kitchen, reads your location and health statistics",
    );

    openRow("Tools");
    expect(screen.queryByRole("switch", { name: "Health statistics" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Radio" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getByRole("button", { name: /^Tools/ })).toHaveTextContent("8 of 9 groups");

    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(replace.mock.calls[0]?.[1].allowances).toEqual({
      cast_tvs: ["kitchen"],
      search_chats: false,
      tools_off: ["radio"],
      tools_on: ["health", "location"],
      shared_pads: {},
      task_pad: false,
      food_log: true,
    });
  });

  const PADS = [
    { id: "p1", name: "House projects", task_id: null },
    { id: "p2", name: "Gift ideas", task_id: null },
  ] as unknown as Awaited<ReturnType<typeof api.sharedPads>>;

  it("picks the shared pads a task's runs may use and turns its own pad on", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    vi.spyOn(api, "sharedPads").mockResolvedValue(PADS);
    vi.spyOn(api, "taskPad").mockResolvedValue({ on: false, pad: null });
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(GROUPED);
    mount();
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    expect(screen.getByRole("button", { name: /^Pads/ })).toHaveTextContent("None");
    openRow("Pads");
    const house = await screen.findByRole("group", { name: "House projects on this task's runs" });
    fireEvent.click(within(house).getByRole("button", { name: "Read" }));
    const gifts = screen.getByRole("group", { name: "Gift ideas on this task's runs" });
    fireEvent.click(within(gifts).getByRole("button", { name: "Edit" }));
    fireEvent.click(within(gifts).getByRole("button", { name: "Off" }));
    fireEvent.click(screen.getByRole("switch", { name: "Its own pad" }));
    expect(screen.getByText(/Saving the task makes the pad/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getByRole("button", { name: /^Pads/ })).toHaveTextContent(
      "Its own pad, 1 shared",
    );
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(replace.mock.calls[0]?.[1].allowances).toMatchObject({
      shared_pads: { p1: "read" },
      task_pad: true,
    });
  });

  it("keeps a picked pad deleted since, so it can be set Off, and opens the task's own pad", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    vi.spyOn(api, "sharedPads").mockResolvedValue(PADS);
    const own = {
      id: "tp",
      name: "Morning brief",
      version: 1,
      size: 0,
      lines: 0,
      top_lines: 0,
      updated_at: "2026-12-22T12:00:00Z",
      deleted_at: null,
      task_id: GROUPED.id,
      last_writer: "owner",
      last_kind: "create",
      chats: 0,
    } as unknown as (typeof PADS)[number];
    vi.mocked(api.sharedPads).mockImplementation(async (_deleted, tasks) => (tasks ? [own] : PADS));
    vi.spyOn(api, "taskPad").mockResolvedValue({ on: true, pad: own });
    vi.spyOn(api, "sharedPadVersions").mockResolvedValue([]);
    vi.spyOn(api, "readSharedPad").mockResolvedValue({
      id: "tp",
      version: 1,
      content: "",
      marks: [],
    });
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(GROUPED);
    const held = {
      ...GROUPED,
      allowances: {
        cast_tvs: [],
        tools_off: [],
        shared_pads: { gone: "edit" as const },
        task_pad: true,
      },
    };
    mount([held, UNGROUPED_TASK]);
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Pads");
    const gone = await screen.findByRole("group", { name: "A deleted pad on this task's runs" });
    expect(within(gone).getByRole("button", { name: "Edit" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(gone).getByRole("button", { name: "Off" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(replace.mock.calls[0]?.[1].allowances?.shared_pads).toEqual({});

    // The own pad opens in the pads sheet, read from the tasks' pads, with no Chats tab.
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Pads");
    fireEvent.click(await screen.findByRole("button", { name: "Open Morning brief" }));
    await waitFor(() => expect(api.sharedPads).toHaveBeenCalledWith(false, true));
    expect(await screen.findByRole("tab", { name: /History/ })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: /Chats/ })).toBeNull();
    expect(await screen.findByRole("button", { name: "Rename" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("counts a task's attachments on its Edit row and opens them in a sheet", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    mount();
    vi.spyOn(api, "taskAttachments").mockResolvedValue([
      {
        id: "a1",
        name: "How to make the video",
        note: "Follow these steps.",
        read_at_start: true,
        filename: "howto.md",
        media_type: "text/markdown",
        size_bytes: 2048,
        is_text: true,
        source: { from: "upload" },
        created_at: FUTURE,
        updated_at: FUTURE,
      },
    ]);
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /^Attachments/ })).toHaveTextContent(
        "1 · 1 read at start",
      ),
    );
    openRow("Attachments");
    const sheet = await screen.findByRole("dialog", { name: "Attachments" });
    expect(within(sheet).getByText("How to make the video")).toBeInTheDocument();
    expect(within(sheet).getByText("Read at start")).toBeInTheDocument();
  });

  it("says when a task's attachments couldn't load, and asks again on a tap", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    mount();
    const read = vi
      .spyOn(api, "taskAttachments")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue([]);
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    const row = () => screen.getByRole("button", { name: /^Attachments/ });
    await waitFor(() => expect(row()).toHaveTextContent("Couldn't load"));
    fireEvent.click(row());
    await waitFor(() => expect(row()).toHaveTextContent("None"));
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("says a task with casting switched off can't cast, and hides the TV picker", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const allowed = { ...GROUPED, allowances: { cast_tvs: ["kitchen"], tools_off: [] } };
    mount([allowed]);
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Tools");
    fireEvent.click(screen.getByRole("switch", { name: "TV casting" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Nothing, asks first",
    );
    openRow("Without asking");
    expect(screen.queryByRole("button", { name: "Kitchen" })).not.toBeInTheDocument();
    expect(screen.getByText(/TV casting is switched off in Tools/)).toBeInTheDocument();
  });

  it("turns a task's food log off on its own, and back on under health", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(GROUPED);
    mount();
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Without asking");
    const food = screen.getByRole("switch", { name: "Food log" });
    expect(food).toHaveAttribute("aria-checked", "true");
    expect(food).not.toBeDisabled();
    fireEvent.click(food);
    expect(food).toHaveAttribute("aria-checked", "false");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(replace.mock.calls[0]?.[1].allowances?.food_log).toBe(false);
  });

  it("lets a jerv task search past chats without asking, unless past chats are off", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(GROUPED);
    mount();
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Without asking");
    fireEvent.click(screen.getByRole("switch", { name: "Search my past chats" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Searches past chats",
    );
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(replace.mock.calls[0]?.[1].allowances?.search_chats).toBe(true);
  });

  it("says on the card that a task reads your location on every run", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const allowed = {
      ...GROUPED,
      allowances: { cast_tvs: ["kitchen"], tools_off: [], tools_on: ["location" as const] },
    };
    mount([allowed]);
    fireEvent.click(await screen.findByText("Morning brief"));
    expect(
      await screen.findByText(
        "Casts to 1 TV without asking, for 30 minutes from each run's start. Reads your location on every run.",
      ),
    ).toBeInTheDocument();
  });

  it("hides the past-chats switch when past chats are off in Tools", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const allowed = {
      ...GROUPED,
      allowances: { cast_tvs: [], search_chats: true, tools_off: ["chats" as const] },
    };
    mount([allowed]);
    fireEvent.click(await screen.findByText("Morning brief"));
    // Nothing it can use, so the card claims nothing.
    expect(screen.queryByText(/past chats without asking/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Nothing, asks first",
    );
    openRow("Without asking");
    expect(screen.queryByRole("switch", { name: "Search my past chats" })).not.toBeInTheDocument();
    expect(screen.getByText(/Past chats are switched off in Tools/)).toBeInTheDocument();
  });

  it("gives another agent's task no allowance rows and saves none", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue(TVS);
    const allowed = {
      ...GROUPED,
      allowances: { cast_tvs: ["kitchen"], tools_off: [] },
    };
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(GROUPED);
    mount([allowed]);
    fireEvent.click(await screen.findByText("Morning brief"));
    // The open card says what the task may do on its own.
    expect(screen.getByText(/Casts to 1 TV/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Agent");
    fireEvent.click(screen.getByRole("button", { name: /Teacher/ }));
    expect(screen.queryByRole("button", { name: /^Without asking/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Tools/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(replace.mock.calls[0]?.[1].allowances?.cast_tvs).toEqual([]);
  });

  it("shows a picked TV the network no longer lists, so it can be switched off", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: [] } as unknown as Awaited<
      ReturnType<typeof api.castTvs>
    >);
    const gone = {
      ...GROUPED,
      allowances: { cast_tvs: ["den"], tools_off: [] },
    };
    mount([gone]);
    fireEvent.click(await screen.findByText("Morning brief"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    openRow("Without asking");
    fireEvent.click(await screen.findByRole("button", { name: "den", pressed: true }));
    expect(screen.getByRole("button", { name: /^Without asking/ })).toHaveTextContent(
      "Nothing, asks first",
    );
  });

  // ---- radio commands: the fourth trigger kind (docs/plans/APRS_CONTROL_PLAN.md P4) ----

  const COMMAND_TASK: Task = {
    ...GROUPED,
    id: "t3",
    group_id: null,
    name: "Open the gate",
    schedule_kind: "on_command",
    schedule_freq: null,
    schedule_time: null,
    command_word: "GATE",
    command_callsign: "KE8XYZ",
    command_counter: 4,
    next_run_at: null,
    latest_run: null,
  };

  const HOME_ID = "11111111-1111-4111-8111-111111111111";
  const PLACES = [
    {
      place_entity_id: HOME_ID,
      name: "Home",
      enabled: true,
      center: { lat: 0, lon: 0 },
      radius_m: 100,
      polygon: null,
    },
    {
      place_entity_id: "off",
      name: "Old office",
      enabled: false,
      center: { lat: 0, lon: 0 },
      radius_m: 100,
      polygon: null,
    },
  ];

  it("heads a place task with where and which way", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    mount([
      {
        ...COMMAND_TASK,
        name: "Dad's home",
        schedule_kind: "on_place",
        command_word: null,
        place_entity_id: HOME_ID,
        place_transition: "enter",
      },
    ]);
    expect(await screen.findByText("When I arrive at Home")).toBeInTheDocument();
  });

  const DEVICE_ID = "22222222-2222-4222-8222-222222222222";

  it("heads a device task with which change fires it", async () => {
    mount([
      {
        ...COMMAND_TASK,
        id: "d1",
        name: "Phone left",
        schedule_kind: "on_device",
        command_word: null,
        device_id: DEVICE_ID,
        device_transition: "offline",
      },
      {
        ...COMMAND_TASK,
        id: "d2",
        name: "Phone back",
        schedule_kind: "on_device",
        command_word: null,
        device_id: DEVICE_ID,
        device_transition: "online",
      },
      {
        ...COMMAND_TASK,
        id: "d3",
        name: "Old phone",
        schedule_kind: "on_device",
        command_word: null,
        device_id: null,
        device_transition: "offline",
      },
    ]);
    expect(await screen.findByText("When a device goes offline")).toBeInTheDocument();
    expect(screen.getByText("When a device comes back online")).toBeInTheDocument();
    expect(screen.getByText("When a device changes · no longer watched")).toBeInTheDocument();
  });

  function watched(now: number) {
    const iso = (t: number) => new Date(t).toISOString();
    const pixel = {
      id: DEVICE_ID,
      name: "Jeff's Pixel",
      mac: "6a:00:00:00:00:01",
      private: true,
      last_ip: "192.168.1.54",
      offline_after_s: 300,
      notify_offline: true,
      notify_online: true,
      online: true,
      state_since: iso(now - 3_600_000),
      last_seen_at: iso(now - 5_000),
      created_at: iso(now - 9 * 86_400_000),
      online_s_24h: 0,
      online_s_7d: 0,
      // Left and came back twice this week.
      spans: [
        {
          online_at: iso(now - 3_600_000),
          last_seen_at: iso(now),
          offline_at: null,
          closed_at: null,
        },
        {
          online_at: iso(now - 30 * 3_600_000),
          last_seen_at: iso(now - 26 * 3_600_000),
          offline_at: iso(now - 26 * 3_600_000),
          closed_at: iso(now - 26 * 3_600_000 + 300_000),
        },
        {
          online_at: iso(now - 50 * 3_600_000),
          last_seen_at: iso(now - 40 * 3_600_000),
          offline_at: iso(now - 40 * 3_600_000),
          closed_at: iso(now - 40 * 3_600_000 + 300_000),
        },
      ],
    };
    return {
      now: iso(now),
      range: "7d" as const,
      devices: [pixel, { ...pixel, id: "d-tv", name: "Living room TV", spans: [] }],
      watch: null,
    };
  }

  it("names a device task's device on its card once the devices are read", async () => {
    vi.spyOn(api, "lanDevices").mockResolvedValue(watched(Date.now()));
    mount([
      {
        ...COMMAND_TASK,
        id: "d1",
        name: "Phone left",
        schedule_kind: "on_device",
        command_word: null,
        device_id: DEVICE_ID,
        device_transition: "offline",
      },
    ]);
    expect(await screen.findByText("When Jeff's Pixel goes offline")).toBeInTheDocument();
  });

  it("makes a device trigger as a sentence, with a dry run of the past week", async () => {
    vi.spyOn(api, "lanDevices").mockResolvedValue(watched(Date.now()));
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Tell me my phone left the Wi-Fi." },
    });
    openRow("Schedule");
    await waitFor(() => expect(api.lanDevices).toHaveBeenCalledWith("7d"));
    fireEvent.click(screen.getByRole("tab", { name: "Device" }));
    // The first watched device is picked, so the sentence reads whole at once.
    expect(await screen.findByText("Runs when Jeff's Pixel goes offline.")).toBeInTheDocument();
    expect(screen.getByText(/would have run/)).toHaveTextContent("would have run 2 times");
    fireEvent.click(screen.getByRole("button", { name: /comes back online/ }));
    expect(screen.getByText("Runs when Jeff's Pixel comes back online.")).toBeInTheDocument();
    expect(screen.getByText(/would have run/)).toHaveTextContent("would have run 3 times");
    fireEvent.click(screen.getByRole("button", { name: /Living room TV/ }));
    expect(screen.getByText(/would have run/)).toHaveTextContent("would have run 0 times");
    fireEvent.click(screen.getByText("Save task"));
    await waitFor(() => expect(createTask).toHaveBeenCalled());
    const body = createTask.mock.calls[0]?.[0];
    expect(body?.schedule_kind).toBe("on_device");
    expect(body?.device_id).toBe("d-tv");
    expect(body?.device_transition).toBe("online");
    // Whether a phone is home is location data, so the yes to follow location comes with it.
    expect(body?.allowances?.tools_on).toContain("location");
  });

  it("says a failed read of the devices, and reads again on Try again", async () => {
    const read = vi
      .spyOn(api, "lanDevices")
      .mockRejectedValueOnce(new Error("the device watch hasn't started on this box"))
      .mockResolvedValue(watched(Date.now()));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Device" }));
    expect(await screen.findByText(/Couldn't read your watched devices/)).toBeInTheDocument();
    expect(screen.queryByText("No watched devices yet.")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    // Read again, the first device is picked for the sentence.
    expect(await screen.findByText("Runs when Jeff's Pixel goes offline.")).toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("re-reads the device names when the screen comes back into view", async () => {
    const read = vi.spyOn(api, "lanDevices").mockResolvedValue(watched(Date.now()));
    mount([
      {
        ...COMMAND_TASK,
        id: "d1",
        name: "Phone left",
        schedule_kind: "on_device",
        command_word: null,
        device_id: DEVICE_ID,
        device_transition: "offline",
      },
    ]);
    expect(await screen.findByText("When Jeff's Pixel goes offline")).toBeInTheDocument();
    // Read once for the list's one device, not again for every reload of the same list.
    expect(read).toHaveBeenCalledTimes(1);
    const renamed = watched(Date.now());
    renamed.devices[0] = {
      ...(renamed.devices[0] as (typeof renamed.devices)[0]),
      name: "Old Pixel",
    };
    read.mockResolvedValue(renamed);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(await screen.findByText("When Old Pixel goes offline")).toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("says there is nothing to pick before a device is watched", async () => {
    vi.spyOn(api, "lanDevices").mockResolvedValue({ ...watched(Date.now()), devices: [] });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Device" }));
    expect(await screen.findByText("No watched devices yet.")).toBeInTheDocument();
  });

  it("saves a device task's device and change back untouched on an edit", async () => {
    const task = {
      ...COMMAND_TASK,
      name: "Phone left",
      schedule_kind: "on_device" as const,
      command_word: null,
      device_id: DEVICE_ID,
      device_transition: "online" as const,
    };
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(task);
    mount([task]);
    fireEvent.click(await screen.findByText("Phone left"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    const body = replace.mock.calls[0]?.[1];
    expect(body?.schedule_kind).toBe("on_device");
    expect(body?.device_id).toBe(DEVICE_ID);
    expect(body?.device_transition).toBe("online");
  });

  it("still saves a device task whose device is no longer watched", async () => {
    const task = {
      ...COMMAND_TASK,
      name: "Old phone",
      schedule_kind: "on_device" as const,
      command_word: null,
      device_id: null,
      device_transition: "offline" as const,
    };
    const replace = vi.spyOn(api, "replaceTask").mockResolvedValue(task);
    mount([task]);
    fireEvent.click(await screen.findByText("Old phone"));
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    const body = replace.mock.calls[0]?.[1];
    expect(body?.schedule_kind).toBe("on_device");
    expect(body?.device_id).toBeNull();
  });

  it("saves a place trigger with its place and direction, and turns on location", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Cast Dad's home to the living room TV." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Place" }));
    // Nothing picked yet: armed against nowhere, so it can't be saved.
    expect(screen.getByText("Save task")).toBeDisabled();
    const pick = await screen.findByLabelText("Place");
    // A switched-off place isn't offered.
    expect(screen.queryByRole("option", { name: "Old office" })).toBeNull();
    fireEvent.change(pick, { target: { value: HOME_ID } });
    fireEvent.click(screen.getByRole("button", { name: "I leave" }));
    expect(screen.getAllByText(/My location history/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText("Save task"));

    await waitFor(() => expect(createTask).toHaveBeenCalled());
    const body = createTask.mock.calls[0]?.[0];
    expect(body?.schedule_kind).toBe("on_place");
    expect(body?.place_entity_id).toBe(HOME_ID);
    expect(body?.place_transition).toBe("exit");
    expect(body?.allowances?.tools_on).toContain("location");
  });

  it("heads a Tile's place task with the Tile's name", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    vi.spyOn(api, "listTiles").mockResolvedValue([
      { id: "t1", name: "Keys", last_heard: null, signal: null, recent: [] },
    ]);
    mount([
      {
        ...COMMAND_TASK,
        name: "Keys home",
        schedule_kind: "on_place",
        command_word: null,
        place_entity_id: HOME_ID,
        place_transition: "exit",
        place_tile_uuid: "t1",
      },
    ]);
    expect(await screen.findByText("When Keys leaves Home")).toBeInTheDocument();
  });

  it("saves a place trigger about one of the owner's Tiles", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    vi.spyOn(api, "listTiles").mockResolvedValue([
      { id: "t1", name: "Keys", last_heard: null, signal: null, recent: [] },
    ]);
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Tell me the keys left." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Place" }));
    fireEvent.change(await screen.findByLabelText("Place"), { target: { value: HOME_ID } });
    fireEvent.change(await screen.findByLabelText("Who"), { target: { value: "t1" } });
    fireEvent.click(screen.getByRole("button", { name: "It leaves" }));
    fireEvent.click(screen.getByText("Save task"));

    await waitFor(() => expect(createTask).toHaveBeenCalled());
    const body = createTask.mock.calls[0]?.[0];
    expect(body?.place_tile_uuid).toBe("t1");
    expect(body?.place_transition).toBe("exit");
  });

  it("reads the owner's words into a place trigger with its only-if rule, and saves it", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    vi.spyOn(api, "listTiles").mockResolvedValue([
      { id: "t1", name: "Keys", last_heard: null, signal: null, recent: [] },
    ]);
    const rule = {
      all: [
        { kind: "days" as const, days: [3, 4, 5] },
        { kind: "between" as const, from: "05:00", until: "12:00" },
        { kind: "tile" as const, tile: "t1", is: "behind" as const },
      ],
    };
    const read = vi.spyOn(api, "ruleFromWords").mockResolvedValue({
      transition: "exit",
      place_entity_id: HOME_ID,
      place_tile_uuid: null,
      conditions: rule,
      assumed: ["the morning read as 5 AM to noon"],
      unknown: [],
      who_is_me: true,
    });
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Tell me I forgot my keys." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Place" }));
    await screen.findByLabelText("Place");
    fireEvent.change(screen.getByLabelText("Say when it runs"), {
      target: { value: "when I leave home wed to fri mornings and I left my keys" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Make it pieces" }));

    expect(await screen.findByText("Check: the morning read as 5 AM to noon.")).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith("when I leave home wed to fri mornings and I left my keys");
    expect(screen.getByLabelText("Place")).toHaveValue(HOME_ID);
    expect(
      screen.getByText(
        "Runs when I leave Home, only if it's Wednesday to Friday and it's between 5 AM and 12 PM and Keys stays behind.",
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByText("Save task"));

    await waitFor(() => expect(createTask).toHaveBeenCalled());
    const body = createTask.mock.calls[0]?.[0];
    expect(body?.place_transition).toBe("exit");
    expect(body?.conditions).toEqual(rule);
  });

  it("offers a place trigger only to the agents that can follow location", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Say hi." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Place" }));
    openRow("Agent");
    // To Curator, the yes moves to its location scope.
    fireEvent.click(screen.getByRole("button", { name: /Curator/ }));
    openRow("Schedule");
    fireEvent.change(await screen.findByLabelText("Place"), { target: { value: HOME_ID } });
    fireEvent.click(screen.getByText("Save task"));
    await waitFor(() => expect(createTask).toHaveBeenCalled());
    const body = createTask.mock.calls[0]?.[0];
    expect(body?.schedule_kind).toBe("on_place");
    expect(body?.domain_scopes).toContain("location");
  });

  it("drops a place trigger when the task moves to an agent that can't follow location", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue(PLACES);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Place" }));
    openRow("Agent");
    fireEvent.click(screen.getByRole("button", { name: /Teacher/ }));
    openRow("Schedule");
    expect(screen.queryByRole("tab", { name: "Place" })).toBeNull();
    expect(screen.getByRole("tab", { name: "On demand" })).toHaveAttribute("aria-selected", "true");
  });

  it("says so when there are no saved places to pick", async () => {
    vi.spyOn(api, "listLocationPlaces").mockResolvedValue([]);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "Place" }));
    expect(await screen.findByText(/No saved places yet/)).toBeInTheDocument();
  });

  it("heads a command task with the word rather than a clock", async () => {
    mount([COMMAND_TASK]);
    // The word is what the owner keys into a radio, so it is the headline; "armed"
    // replaces the next-run time a scheduled task shows, because there isn't one.
    // The window is part of the headline: a command armed Mon-Fri and one armed daily
    // used to read identically here, which is the same omission as a health line that
    // cannot tell a quiet channel from a dead one.
    expect(await screen.findByText("On command · GATE · armed always")).toBeInTheDocument();
  });

  it("says a locked command is stopped, and offers the way out", async () => {
    const unlock = vi.spyOn(api, "unlockCommand").mockResolvedValue(COMMAND_TASK);
    mount([{ ...COMMAND_TASK, command_failures: 5, command_locked: true }]);
    fireEvent.click(await screen.findByText("Open the gate"));

    // The owner runs this box with no terminal, so the way out of a lockout is a button.
    expect(screen.getByText(/Nothing will fire until you unlock it/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Unlock" }));
    await waitFor(() => expect(unlock).toHaveBeenCalledWith("t3"));
  });

  it("sends the word, the callsign and the window when a command is saved", async () => {
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    vi.spyOn(api, "rotateCommandKey").mockResolvedValue({
      word: "GATE",
      key: "AAAA",
    });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Open the gate." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "On command" }));
    fireEvent.change(screen.getByLabelText("Command word"), {
      target: { value: "gate" },
    });
    fireEvent.change(screen.getByLabelText("Callsign"), {
      target: { value: "ke8xyz" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Armed in a window" }));
    fireEvent.click(screen.getByText("Save task"));

    await waitFor(() => expect(createTask).toHaveBeenCalled());
    const body = createTask.mock.calls[0]?.[0];
    expect(body?.command_word).toBe("GATE");
    expect(body?.command_callsign).toBe("KE8XYZ");
    // The window is only sent when the owner asked for one — the default is armed
    // whenever the task is enabled.
    expect(body?.command_from).toBe("06:00");
    expect(body?.command_days?.length).toBeGreaterThan(0);
  });

  it("shows the new command's key once, and only after it exists", async () => {
    const rotate = vi.spyOn(api, "rotateCommandKey").mockResolvedValue({
      word: "GATE",
      key: "MFRGGZDFMZTWQ2LKNNWG23TP",
    });
    vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Open the gate." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "On command" }));
    fireEvent.change(screen.getByLabelText("Command word"), {
      target: { value: "GATE" },
    });
    fireEvent.click(screen.getByText("Save task"));

    // The box generates the secret; this is the one moment it can be read.
    expect(await screen.findByText("MFRGGZDFMZTWQ2LKNNWG23TP")).toBeInTheDocument();
    expect(rotate).toHaveBeenCalledWith("t3");
  });

  it("will not save a command with no word", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Open the gate." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "On command" }));

    // A command with no word is armed against nothing while looking, in the list,
    // exactly like one that works.
    expect(screen.getByText("Save task")).toBeDisabled();
  });

  it("warns when a command can reach a firewalled domain", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "On command" }));
    expect(screen.queryByText(/reads a firewalled domain/)).not.toBeInTheDocument();

    openRow("Agent");
    fireEvent.click(screen.getByRole("button", { name: /curator/i }));

    // The default preset carries every scope, so switching to the KB agent is what
    // makes the reach real — and the warning is the mock's cap, not a block.
    expect(screen.getByText(/reads a firewalled domain/)).toBeInTheDocument();
  });
  it("offers the one-shot arming mode the mock specifies", async () => {
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    vi.spyOn(api, "rotateCommandKey").mockResolvedValue({ word: "GATE", key: "AAAA" });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Let the driver in." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "On command" }));
    fireEvent.change(screen.getByLabelText("Command word"), { target: { value: "DROP" } });

    // The delivery-driver command: hand out one code for one job
    // (docs/mocks/aprs/b-trigger-editor.html, shape A — "Once disarms after it fires").
    fireEvent.click(screen.getByRole("button", { name: "Armed once" }));
    fireEvent.click(screen.getByText("Save task"));

    await waitFor(() => expect(createTask).toHaveBeenCalled());
    expect(createTask.mock.calls[0]?.[0].command_once).toBe(true);
  });

  it("never sends a window with no days, which the box would read as every day", async () => {
    const createTask = vi.spyOn(api, "createTask").mockResolvedValue(COMMAND_TASK);
    vi.spyOn(api, "rotateCommandKey").mockResolvedValue({ word: "GATE", key: "AAAA" });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByPlaceholderText(/Tell the agent/), {
      target: { value: "Open the gate." },
    });
    openRow("Schedule");
    fireEvent.click(screen.getByRole("tab", { name: "On command" }));
    fireEvent.change(screen.getByLabelText("Command word"), { target: { value: "GATE" } });
    fireEvent.click(screen.getByRole("button", { name: "Armed in a window" }));

    // Deselect every day: the screen then shows an empty selection, which reads as
    // "never", while an empty day set means EVERY day to the box. A narrowing control
    // that silently widens is the wrong direction for a security control.
    for (const label of ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]) {
      const chip = screen.queryByRole("button", { name: label, pressed: true });
      if (chip) fireEvent.click(chip);
    }
    fireEvent.click(screen.getByText("Save task"));

    await waitFor(() => expect(createTask).toHaveBeenCalled());
    expect(createTask.mock.calls[0]?.[0].command_days).toEqual([0, 1, 2, 3, 4, 5, 6]);
  });

  it("shows which days a command is armed on, not just the hours", async () => {
    mount([
      {
        ...COMMAND_TASK,
        command_days: [1, 2, 3, 4, 5],
        command_from: "06:00",
        command_until: "09:00",
      },
    ]);

    expect(
      await screen.findByText("On command · GATE · armed weekdays 06:00–09:00"),
    ).toBeInTheDocument();
  });
});

describe("TasksScreen: Upcoming (future tasks)", () => {
  beforeEach(() => localStorage.clear());

  it("adds an amber Upcoming chip and, in All, puts Upcoming above the standing tasks", async () => {
    mount(undefined, undefined, ftBoard());
    const chip = await screen.findByRole("tab", { name: /^Upcoming/ });
    expect(chip.className).toContain("upcoming");
    expect(within(chip).getByText("7")).toBeTruthy();
    const upcoming = screen.getByRole("heading", { name: "Upcoming" });
    const money = screen.getByRole("heading", { name: "Money" });
    expect(upcoming.compareDocumentPosition(money) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The standing cards are unchanged beside it.
    expect(screen.getByText("Morning brief")).toBeTruthy();
  });

  it("filters to future tasks only, with the budget bar", async () => {
    mount(undefined, undefined, ftBoard({ open: 5 }));
    fireEvent.click(await screen.findByRole("tab", { name: /^Upcoming/ }));
    expect(screen.queryByText("Morning brief")).toBeNull();
    expect(screen.getByText(/of 50 set/).textContent).toBe("5 of 50 set");
    expect(screen.getByText("Ask how the new shoes feel")).toBeTruthy();
  });

  it("leaves Upcoming alone in organize mode: no grips on its rows", async () => {
    mount(undefined, undefined, ftBoard());
    await screen.findByRole("tab", { name: /^Upcoming/ });
    fireEvent.click(screen.getByRole("button", { name: "Organize groups and order" }));
    expect(screen.getByText("Ask how the new shoes feel")).toBeTruthy();
    const grips = screen.getAllByRole("button", { name: /^Reorder / });
    expect(grips.map((g) => g.getAttribute("aria-label"))).toEqual([
      expect.stringContaining("Morning brief"),
      expect.stringContaining("Ad hoc digest"),
    ]);
  });

  it("opens a chat from its card's head and a row's detail sheet from the row", async () => {
    const { onOpenSession } = mount(undefined, undefined, ftBoard());
    fireEvent.click(await screen.findByRole("button", { name: "Open the chat Garden plan" }));
    expect(onOpenSession).toHaveBeenCalledWith("c-garden", "jerv");
    fireEvent.click(screen.getByRole("button", { name: /^Which seeds to start indoors: details/ }));
    expect(screen.getByRole("dialog", { name: "Future task" })).toBeTruthy();
    expect(screen.getByDisplayValue("Which seeds to start indoors")).toBeTruthy();
  });

  it("shows the page as before when the future tasks can't be read", async () => {
    mount();
    expect(await screen.findByText("Morning brief")).toBeTruthy();
    expect(screen.queryByRole("tab", { name: /^Upcoming/ })).toBeNull();
  });

  it("shows how many watches run on the box, and in which chats, behind a Watching chip", async () => {
    const watch = (over: Partial<BoxWatch>): BoxWatch => ({
      id: "wa1",
      session_id: "c-launch",
      chat_title: "Launch night",
      agent: "jerv",
      name: "Airspace sweep",
      state: "watching",
      every_seconds: 120,
      expires_at: new Date(Date.now() + 3_600_000).toISOString(),
      failing: false,
      ...over,
    });
    const { onOpenSession } = mount(undefined, undefined, null, [
      watch({}),
      watch({ id: "wa2", name: "Countdown", state: "paused" }),
      watch({ id: "wa3", session_id: "c-pulse", chat_title: "Pulse", name: "HR", failing: true }),
    ]);
    const chip = await screen.findByRole("tab", { name: /^Watching/ });
    expect(chip.textContent).toBe("Watching 3");
    fireEvent.click(chip);
    expect(screen.getByText(/3 of 10 watches on the box, in 2 chats/)).toBeTruthy();
    // One card per watch, as its chat's Tasks tab draws it, with the chat it lives in.
    expect(screen.getAllByText("in Launch night")).toHaveLength(2);
    expect(screen.getByText("in Pulse")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Resume Countdown" })).toBeTruthy();
    expect(screen.getByText(/^Failing/)).toBeTruthy();
    // A tap opens its chat at the turn that set it.
    fireEvent.click(
      screen.getByRole("button", {
        name: "Airspace sweep: open the chat where you set this watch",
      }),
    );
    expect(onOpenSession).toHaveBeenCalledWith("c-launch", "jerv");
    expect(pendingWatchJump("c-launch")).toBe("wa1");
  });

  it("goes back to All when the last watch ends while Watching is open", async () => {
    const { box } = mount(undefined, undefined, null, [
      {
        id: "wa1",
        session_id: "c-launch",
        chat_title: "Launch night",
        agent: "jerv",
        name: "Airspace sweep",
        state: "watching",
        every_seconds: 120,
        expires_at: new Date(Date.now() + 3_600_000).toISOString(),
        failing: false,
      },
    ]);
    fireEvent.click(await screen.findByRole("tab", { name: /^Watching/ }));
    expect(screen.getByText(/1 of 10 watches on the box/)).toBeTruthy();
    box.mockResolvedValue({ watches: [], max: 10 });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.queryByRole("tab", { name: /^Watching/ })).toBeNull());
    expect(screen.getByRole("tab", { name: /^All/ }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByText("Morning brief")).toBeTruthy();
  });

  it("shows no Watching chip while nothing is watched", async () => {
    mount();
    await screen.findByText("Morning brief");
    expect(screen.queryByRole("tab", { name: /^Watching/ })).toBeNull();
  });
});
