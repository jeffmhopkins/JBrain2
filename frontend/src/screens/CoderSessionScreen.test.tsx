import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentSession, ChatEvent, ChatRequest, TranscriptTurn } from "../agent/types";
import { ApiError, api } from "../api/client";
import type { CoderSession, CoderSessionDetail } from "../coder/types";
import { stubFullBrainDeps } from "../test/agentStubs";
import { CoderSessionScreen, SESSION_POLL_MS } from "./CoderSessionScreen";

// xterm draws on a canvas jsdom does not have; a stand-in lets the terminal pane mount and
// dial its socket. The byte and resize wiring is unit-tested in terminal/terminal.test.ts.
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    loadAddon() {}
    open() {}
    focus() {}
    write() {}
    dispose() {}
    onData() {
      return { dispose() {} };
    }
    onResize() {
      return { dispose() {} };
    }
  },
}));
vi.mock("@xterm/addon-fit", () => ({
  FitAddon: class {
    fit() {}
  },
}));

const sockets: FakeWS[] = [];
class FakeWS {
  binaryType = "blob";
  readyState = 1;
  url: string;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  constructor(url: string) {
    this.url = url;
    sockets.push(this);
  }
  send() {}
  close() {}
}

function row(over: Partial<CoderSession> = {}): CoderSession {
  const now = new Date().toISOString();
  return {
    sid: "s1",
    owner_id: "o",
    session_id: "chat-1",
    state: "running",
    repo_url: "https://github.com/acme/widgets",
    branch: "main",
    model: "Flash-Next",
    network_mode: "code",
    extra_hosts: [],
    turn_open_until: null,
    created_at: now,
    last_owner_activity_at: now,
    started_at: now,
    stopped_reason: null,
    desktop: false,
    hold: null,
    ...over,
  };
}

function detail(over: Partial<CoderSession> = {}): CoderSessionDetail {
  return { ...row(over), live: null, hold: over.hold ?? null };
}

const CHAT: AgentSession = {
  id: "chat-1",
  title: "acme/widgets",
  status: "active",
  agent: "coder",
  domain_scopes: [],
  subject_ids: [],
  created_at: "2026-12-12T00:00:00Z",
  last_active_at: "2026-12-12T00:00:00Z",
};

const TURNS: TranscriptTurn[] = [
  { role: "user", content: "fix the retry", tools: [] },
  {
    role: "assistant",
    content: "Done — see [the guide](https://evil.example.net/x).",
    plan: [
      { content: "Find the loop", status: "completed", priority: "high" },
      { content: "Add a test", status: "in_progress", priority: "medium" },
      { content: "Run the suite", status: "pending", priority: "low" },
    ],
    tools: [
      {
        id: "t1",
        name: "coder.other",
        ok: true,
        args: { title: "2 todos", locations: [] },
        summary: JSON.stringify([
          { content: "Install rust", status: "completed", priority: "high" },
          { content: "Build it", status: "pending", priority: "high" },
        ]),
        sources: [],
      },
      {
        id: "x1",
        name: "coder.execute",
        ok: true,
        args: { title: "cargo build", locations: [] },
        summary: "Compiling jc v0.1",
        sources: [],
      },
      {
        id: "x2",
        name: "coder.execute",
        ok: false,
        args: { title: "cargo test", locations: [] },
        summary: "1 failed\n\n(exit 101)",
        sources: [],
      },
      {
        id: "r1",
        name: "coder.read",
        ok: true,
        args: { title: "", locations: ["a.py"] },
        sources: [],
      },
      {
        id: "r2",
        name: "coder.read",
        ok: true,
        args: { title: "", locations: ["b.py"] },
        sources: [],
      },
      {
        id: "e1",
        name: "coder.edit",
        ok: true,
        args: { title: "", locations: ["a.py"] },
        sources: [],
        view: {
          view: "diff",
          surface: "inline",
          refs: [],
          data: {
            path: "a.py",
            diff: "@@ -1 +1 @@\n-old\n+new\n",
            added: 1,
            removed: 1,
            truncated: false,
          },
        },
      },
    ],
  },
];

function deps() {
  return stubFullBrainDeps({
    listSessions: vi.fn(async () => [CHAT]),
    getTranscript: vi.fn(async () => TURNS),
  });
}

beforeEach(() => {
  localStorage.clear();
  sockets.length = 0;
  vi.stubGlobal("WebSocket", FakeWS);
  // The composer's context meter reads the compaction levels.
  vi.spyOn(api, "getSettings").mockResolvedValue({} as never);
  vi.spyOn(api, "coderJervDesktop").mockResolvedValue({ sid: null, session: null });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("CoderSessionScreen", () => {
  it("opens the session's own chat and renders its plan, Worked rows and diff", async () => {
    const d = deps();
    const { container } = render(
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} onOpenVitals={vi.fn()} />,
    );
    expect(await screen.findByText("Find the loop")).toBeInTheDocument();
    expect(d.getTranscript).toHaveBeenCalledWith("chat-1");
    expect(screen.getByRole("button", { name: /^Box vitals/ })).toBeInTheDocument();
    // One chat UI with jerv's: no Coder-only view to switch to.
    expect(screen.queryByRole("button", { name: "Detail" })).toBeNull();
    expect(screen.getByText("in progress")).toBeInTheDocument();
    // The plan pill in the composer keeps it in reach once the card scrolls away, as jerv's.
    const pill = screen.getByRole("button", { name: "Plan: 1 of 3 done" });
    expect(pill.closest(".composer-foot")).not.toBeNull();
    expect(pill).toHaveTextContent("plan · 1/3");
    fireEvent.click(pill);
    expect(await screen.findByRole("dialog", { name: "Plan" })).toBeInTheDocument();
    expect(screen.getAllByText("Run the suite")).toHaveLength(2);
    // A Build turn's checklist is progress, not a proposal: nothing to build.
    expect(screen.queryByRole("button", { name: "Build this plan" })).toBeNull();
    // An agent-written link names the host it really goes to.
    expect(screen.getByText("evil.example.net")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Worked/ }));
    expect(screen.getByText("Read 2 files")).toBeInTheDocument();
    // The todo tool's call reads as the plan it wrote, not as its JSON.
    fireEvent.click(screen.getByText("Updated the plan"));
    expect(screen.getAllByText("1 of 2 done").length).toBeGreaterThan(0);
    expect(screen.getByText("Install rust")).toBeInTheDocument();
    // A run of commands opens as one terminal: prompt lines with their output under them,
    // a failed one marked.
    fireEvent.click(screen.getByText("Ran 2 commands"));
    const term = screen.getByRole("log", { name: "Commands" });
    expect(term).toHaveTextContent("$cargo build");
    expect(term).toHaveTextContent("Compiling jc v0.1");
    expect(term.querySelector(".fb-term-run.bad")).toHaveTextContent("(exit 101)");
    fireEvent.click(screen.getByText("Edited a file"));
    expect(container.querySelector(".cdiff-ln.add")).toHaveTextContent("new");
    expect(container.querySelector(".cdiff-ln.del")).toHaveTextContent("old");
  });

  it("keeps a lone command's terminal inside its closed step's clip", async () => {
    const turns: TranscriptTurn[] = [
      { role: "user", content: "log", tools: [] },
      {
        role: "assistant",
        content: "Done.",
        tools: [
          {
            id: "x1",
            name: "coder.execute",
            ok: true,
            args: { title: "git log" },
            summary: "abc",
            sources: [],
          },
        ],
      },
    ];
    const d = stubFullBrainDeps({
      listSessions: vi.fn(async () => [CHAT]),
      getTranscript: vi.fn(async () => turns),
    });
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: /Worked/ }));
    const term = screen.getByRole("log", { name: "Commands" });
    // The clip is what hides a closed step's detail; outside it the block's own padding
    // and border showed as a sliver under every command row.
    expect(term.parentElement).toHaveClass("fb-step-di");
  });

  it("reads the desktop's steps as what the agent did on screen, in the answer's foot", async () => {
    const desk = (id: string, title: string) => ({
      id,
      name: "coder.other",
      ok: true,
      args: { title },
      sources: [],
    });
    const turns: TranscriptTurn[] = [
      { role: "user", content: "open it", tools: [] },
      {
        role: "assistant",
        content: "Opened.",
        reasoning: "Screenshot first.",
        tools: [
          desk("d1", "desktop_screenshot"),
          desk("d2", "desktop_click"),
          desk("d3", "desktop_type"),
          desk("d4", "desktop_screenshot"),
          desk("d5", "desktop_screenshot"),
        ],
      },
    ];
    const d = stubFullBrainDeps({
      listSessions: vi.fn(async () => [CHAT]),
      getTranscript: vi.fn(async () => turns),
    });
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />);
    const prose = (await screen.findByText("Opened.")).closest(".bubble");
    // Thinking and Worked share the answer's foot, as in jerv's chat.
    const worked = screen.getByRole("button", { name: /Worked/ });
    expect(prose?.contains(worked)).toBe(true);
    expect(prose?.querySelector(".fb-activity")).toHaveTextContent(/Thought/);
    fireEvent.click(worked);
    expect(screen.getAllByText("Took a screenshot").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Clicked").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Typed").length).toBeGreaterThan(0);
    // A run of one desktop action folds; different actions stay apart.
    expect(screen.getByText("Took 2 screenshots")).toBeInTheDocument();
    expect(screen.queryByText("desktop_click")).toBeNull();
  });

  it("answers the agent's question with a tap, in the chat", async () => {
    const askView = {
      view: "coder_ask",
      surface: "inline" as const,
      refs: [],
      data: {
        question: "Which storage?",
        options: [
          { label: "SQLite", description: "One file." },
          { label: "Postgres", description: "" },
        ],
        recommended: 1,
      },
    };
    const turns: TranscriptTurn[] = [
      { role: "user", content: "add storage", tools: [] },
      {
        role: "assistant",
        content: "I need one decision.",
        tools: [{ id: "q1", name: "coder.other", ok: true, sources: [], view: askView }],
      },
    ];
    const chat = vi.fn(async function* (_body: ChatRequest): AsyncGenerator<ChatEvent> {});
    const d = stubFullBrainDeps({
      listSessions: vi.fn(async () => [CHAT]),
      getTranscript: vi.fn(async () => turns),
      chat,
    });
    // In Plan mode, so the answer must carry it: the agent may have restarted into Build.
    localStorage.setItem("jbrain.coder.mode.s1", "plan");
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />);
    const card = await screen.findByRole("region", { name: "Question" });
    expect(card).toHaveTextContent("Which storage?");
    expect(card).toHaveTextContent("Or type your own answer below.");
    const pick = screen.getByRole("button", { name: /Postgres/ });
    expect(pick).toHaveTextContent("Recommended");
    fireEvent.click(pick);
    await waitFor(() => expect(chat).toHaveBeenCalled());
    expect(chat.mock.calls[0]?.[0]).toMatchObject({
      session_id: "chat-1",
      message: "Postgres",
      coder_mode: "plan",
    });
    // Answered: the card reads back the answer and takes no second tap.
    await waitFor(() => expect(card).toHaveTextContent("You answered: Postgres"));
    expect(screen.getByRole("button", { name: /SQLite/ })).toBeDisabled();
  });

  it("uses the one omnibox without the home mode row, and sends a turn into this chat", async () => {
    const chat = vi.fn(async function* (_body: ChatRequest): AsyncGenerator<ChatEvent> {});
    const d = stubFullBrainDeps({
      listSessions: vi.fn(async () => [CHAT]),
      chat,
    });
    const { container } = render(
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />,
    );
    await screen.findByText("Tell the coder what to change.");
    expect(container.querySelector(".omnibox")).not.toBeNull();
    // The home modes are doors out of this screen: the box's only tabs are Build | Plan.
    expect(screen.queryByRole("tab", { name: /Entry|Research|Brain/ })).toBeNull();
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "add a test" } });
    fireEvent.click(screen.getByLabelText("Send"));
    await waitFor(() => expect(chat).toHaveBeenCalled());
    expect(chat.mock.calls[0]?.[0]).toMatchObject({ session_id: "chat-1", message: "add a test" });
  });

  it("sends Build by default, Plan once toggled, and builds a plan with one tap", async () => {
    const chat = vi.fn(async function* (_body: ChatRequest): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "1. Add the test. 2. Fix the bug." };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const d = stubFullBrainDeps({ listSessions: vi.fn(async () => [CHAT]), chat });
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />);
    await screen.findByText("Tell the coder what to change.");
    const modes = screen.getByRole("group", { name: "Agent mode" });
    const build = within(modes).getByRole("button", { name: "Build" });
    expect(build).toHaveAttribute("aria-pressed", "true");
    // The tabs head the composer, the way the home box's mode row does.
    expect(modes.closest(".omnibox")).not.toBeNull();
    fireEvent.click(within(modes).getByRole("button", { name: "Plan" }));
    expect(screen.getByLabelText("Composer")).toHaveAttribute(
      "placeholder",
      "Ask the coder for a plan. Reads and proposes; changes nothing.",
    );
    expect(localStorage.getItem("jbrain.coder.mode.s1")).toBe("plan");
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "fix the bug" } });
    fireEvent.click(screen.getByLabelText("Send"));
    await waitFor(() => expect(chat).toHaveBeenCalledTimes(1));
    expect(chat.mock.calls[0]?.[0]).toMatchObject({ message: "fix the bug", coder_mode: "plan" });
    // The answered plan goes into the composer as a pill awaiting approval; its sheet holds
    // the plan and the Build button.
    const pill = await screen.findByRole("button", { name: "Plan: awaiting approval" });
    expect(pill.closest(".composer-foot")).not.toBeNull();
    fireEvent.click(pill);
    const sheet = await screen.findByRole("dialog", { name: "Plan" });
    expect(within(sheet).getByText(/Add the test/)).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: "Build this plan" }));
    await waitFor(() => expect(chat).toHaveBeenCalledTimes(2));
    expect(chat.mock.calls[1]?.[0]).toMatchObject({
      message: "The plan is approved. Go ahead and build it.",
      coder_mode: "build",
    });
    expect(build).toHaveAttribute("aria-pressed", "true");
    expect(localStorage.getItem("jbrain.coder.mode.s1")).toBeNull();
  });

  it("offers no build after a Build turn, and remembers a Plan pick on this device", async () => {
    localStorage.setItem("jbrain.coder.mode.s1", "plan");
    const chat = vi.fn(async function* (_body: ChatRequest): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "Done." };
      yield { type: "done", stop_reason: "end_turn" };
    });
    const d = stubFullBrainDeps({ listSessions: vi.fn(async () => [CHAT]), chat });
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />);
    await screen.findByText("Tell the coder what to change.");
    const modes = screen.getByRole("group", { name: "Agent mode" });
    expect(within(modes).getByRole("button", { name: "Plan" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(modes).getByRole("button", { name: "Build" }));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByLabelText("Send"));
    await screen.findByText("Done.");
    expect(chat.mock.calls[0]?.[0]).toMatchObject({ coder_mode: "build" });
    fireEvent.click(within(modes).getByRole("button", { name: "Plan" }));
    expect(screen.queryByRole("button", { name: "Plan: awaiting approval" })).toBeNull();
  });

  it("attaches files: uploaded into this chat, their ids riding the turn", async () => {
    const chat = vi.fn(async function* (_body: ChatRequest): AsyncGenerator<ChatEvent> {});
    const uploadChatAttachment = vi.fn(async (_sid: string, file: File) => ({
      id: `att-${file.name}`,
      filename: file.name,
      media_type: file.type || "application/octet-stream",
      size_bytes: file.size,
    }));
    const d = stubFullBrainDeps({
      listSessions: vi.fn(async () => [CHAT]),
      chat,
      uploadChatAttachment,
    });
    const { container } = render(
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />,
    );
    await screen.findByText("Tell the coder what to change.");
    expect(screen.getByLabelText("Attach files")).toBeInTheDocument();
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const log = new File(["boom"], "crash.log", { type: "" });
    fireEvent.change(input, { target: { files: [log] } });
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "why?" } });
    fireEvent.click(screen.getByLabelText("Send"));
    await waitFor(() => expect(chat).toHaveBeenCalled());
    expect(uploadChatAttachment).toHaveBeenCalledWith("chat-1", log);
    expect(chat.mock.calls[0]?.[0]).toMatchObject({
      session_id: "chat-1",
      message: "why?",
      attachment_ids: ["att-crash.log"],
    });
  });

  it("settles a refused turn at once and shows the api's reason", async () => {
    const chat = vi.fn(async function* (_body: ChatRequest): AsyncGenerator<ChatEvent> {
      yield* [];
      throw new ApiError(409, "a turn is already running for this session");
    });
    const chatResume = vi.fn(async function* (): AsyncGenerator<ChatEvent> {});
    const d = stubFullBrainDeps({ listSessions: vi.fn(async () => [CHAT]), chat, chatResume });
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />);
    await screen.findByText("Tell the coder what to change.");
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByLabelText("Send"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "a turn is already running for this session",
    );
    // No recovery loop: the composer is free again, not stuck on Stop.
    await waitFor(() => expect(screen.getByLabelText("Send")).toBeInTheDocument());
    expect(chatResume).not.toHaveBeenCalled();
  });

  it("dials no terminal until its tab is first opened", async () => {
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    await screen.findByText("Find the loop");
    expect(sockets).toHaveLength(0);
    fireEvent.click(screen.getByRole("tab", { name: "Terminal" }));
    await waitFor(() => expect(sockets).toHaveLength(1));
    fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
    expect(sockets).toHaveLength(1);
  });

  it("shows why a turn is held, with a ticking wait", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const since = new Date(Date.now() - 42_000).toISOString();
    vi.spyOn(api, "coderSession").mockResolvedValue(detail({ hold: { reason: "busy", since } }));
    render(
      <CoderSessionScreen
        initial={row({ hold: { reason: "busy", since } })}
        onClose={vi.fn()}
        fbDeps={deps()}
      />,
    );
    expect(await screen.findByText("Waiting for the model")).toBeInTheDocument();
    expect(screen.getByText(/0:42/)).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(screen.getByText(/0:4[5-6]/)).toBeInTheDocument();
    expect(screen.getByText("turn held, not hung")).toBeInTheDocument();
  });

  it("reads each hold reason, and drops the line once the hold ends", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const since = new Date().toISOString();
    vi.spyOn(api, "coderSession")
      .mockResolvedValueOnce(detail({ hold: { reason: "update", since } }))
      .mockResolvedValueOnce(detail({ hold: { reason: "reattach", since } }))
      .mockResolvedValue(detail());
    render(
      <CoderSessionScreen
        initial={row({ hold: { reason: "busy", since } })}
        onClose={vi.fn()}
        fbDeps={deps()}
      />,
    );
    await screen.findByText("Waiting for the model");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SESSION_POLL_MS + 10);
    });
    expect(screen.getByText("Waiting for the box update to finish")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SESSION_POLL_MS + 10);
    });
    expect(screen.getByText("Reconnecting")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SESSION_POLL_MS + 10);
    });
    expect(screen.queryByText("turn held, not hung")).toBeNull();
  });

  it("keeps a stopped session's chat readable and trades the composer for Start again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const start = vi.spyOn(api, "coderStart").mockResolvedValue(row({ state: "creating" }));
    vi.spyOn(api, "coderSession").mockResolvedValue(detail());
    const { container } = render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    expect(await screen.findByText("Find the loop")).toBeInTheDocument();
    expect(container.querySelector(".omnibox")).toBeNull();
    expect(screen.getAllByText(/Stopped · the disk is kept/)[0]).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Start again" })[0] as HTMLElement);
    // Left as it was, the desktop is not named: the session keeps what it had.
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1", { desktop: undefined }));
    expect((await screen.findAllByText(/Starting the sandbox/))[0]).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SESSION_POLL_MS + 10);
    });
    expect(container.querySelector(".omnibox")).not.toBeNull();
  });

  it("keeps a stopped session's checklist on its own row, and draws no empty row", async () => {
    const { container, unmount } = render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    expect(await screen.findByText("Find the loop")).toBeInTheDocument();
    const pill = screen.getByRole("button", { name: "Plan: 1 of 3 done" });
    expect(pill.closest(".coder-modebar")).not.toBeNull();
    unmount();
    const bare = stubFullBrainDeps({
      listSessions: vi.fn(async () => [CHAT]),
      getTranscript: vi.fn(
        async (): Promise<TranscriptTurn[]> => [{ role: "user", content: "hi", tools: [] }],
      ),
    });
    const again = render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={bare} />,
    );
    expect(await screen.findByText("hi")).toBeInTheDocument();
    expect(again.container.querySelector(".coder-modebar")).toBeNull();
    expect(container.querySelector(".coder-modebar")).toBeNull();
  });

  it("shows a refused start's detail as the api said it", async () => {
    vi.spyOn(api, "coderStart").mockRejectedValue(
      new ApiError(409, "session s9 holds Qwen4; one model at a time"),
    );
    render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(
      (await screen.findAllByRole("button", { name: "Start again" }))[0] as HTMLElement,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "session s9 holds Qwen4; one model at a time",
    );
  });

  it("starts a stopped session with the desktop switched, one switch for both panes", async () => {
    const start = vi
      .spyOn(api, "coderStart")
      .mockResolvedValue(row({ state: "creating", desktop: true }));
    render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    const chat = (await screen.findAllByLabelText("Desktop"))[0] as HTMLElement;
    expect(within(chat).getByRole("button", { name: "Off" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(chat).getByRole("button", { name: "On" }));
    // The terminal's copy of the panel shows the same choice.
    fireEvent.click(screen.getByRole("tab", { name: /Terminal/ }));
    const term = screen.getAllByLabelText("Desktop").at(-1) as HTMLElement;
    expect(within(term).getByRole("button", { name: "On" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(screen.getAllByRole("button", { name: "Start again" }).at(-1) as HTMLElement);
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1", { desktop: true }));
  });

  it("names no desktop when the switch is put back as it was", async () => {
    const start = vi.spyOn(api, "coderStart").mockResolvedValue(row({ state: "creating" }));
    render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    const chat = (await screen.findAllByLabelText("Desktop"))[0] as HTMLElement;
    fireEvent.click(within(chat).getByRole("button", { name: "On" }));
    fireEvent.click(within(chat).getByRole("button", { name: "Off" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Start again" })[0] as HTMLElement);
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1", { desktop: undefined }));
  });

  it("leaves a restart refused after its stop on the stopped row, with why", async () => {
    vi.spyOn(api, "coderStop").mockResolvedValue(row({ state: "stopped" }));
    vi.spyOn(api, "coderStart").mockRejectedValue(
      new ApiError(409, "the desktop needs a model that can see images, and m cannot"),
    );
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Restart with the desktop/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Stopped, but not started again: the desktop needs a model that can see images",
    );
    expect(screen.getAllByText(/Stopped · the disk is kept/)[0]).toBeInTheDocument();
    // The switch keeps what was asked, so Start again can retry it or be switched off.
    const chat = screen.getAllByLabelText("Desktop")[0] as HTMLElement;
    expect(within(chat).getByRole("button", { name: "On" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("disables Stop and Restart while a restart is under way", async () => {
    let finish: (r: CoderSession) => void = () => undefined;
    const pending = new Promise<CoderSession>((r) => {
      finish = r;
    });
    const stop = vi.spyOn(api, "coderStop").mockReturnValue(pending);
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Restart with the desktop/ }));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.getByRole("menuitem", { name: /Stop/ })).toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Restart/ })).toBeDisabled();
    expect(stop).toHaveBeenCalledTimes(1);
    vi.spyOn(api, "coderStart").mockResolvedValue(row({ state: "creating", desktop: true }));
    await act(async () => finish(row({ state: "stopped" })));
  });

  it("restarts a running session with the desktop switched, from the ⋯ menu", async () => {
    const stop = vi.spyOn(api, "coderStop").mockResolvedValue(row({ state: "stopped" }));
    const start = vi
      .spyOn(api, "coderStart")
      .mockResolvedValue(row({ state: "creating", desktop: false }));
    render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Restart without the desktop/ }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1", { desktop: false }));
    expect(stop).toHaveBeenCalledWith("s1");
    expect(stop.mock.invocationCallOrder[0]).toBeLessThan(
      start.mock.invocationCallOrder[0] as number,
    );
  });

  it("gives a desktop session to Jerv and takes it back, from the ⋯ menu", async () => {
    const give = vi
      .spyOn(api, "coderGiveJervDesktop")
      .mockResolvedValueOnce({ sid: "s1", session: null })
      .mockResolvedValueOnce({ sid: null, session: null });
    render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Give this desktop to Jerv/ }));
    await waitFor(() => expect(give).toHaveBeenCalledWith("s1"));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Take this desktop back/ }));
    await waitFor(() => expect(give).toHaveBeenLastCalledWith(null));
  });

  it("offers Jerv no session without its desktop, and shows a refusal", async () => {
    const { unmount } = render(
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    await waitFor(() => expect(api.coderJervDesktop).toHaveBeenCalled());
    expect(screen.queryByRole("menuitem", { name: /Jerv/ })).toBeNull();
    unmount();
    vi.spyOn(api, "coderGiveJervDesktop").mockRejectedValue(
      new ApiError(409, "restart it with the desktop first"),
    );
    render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Give this desktop to Jerv/ }));
    expect(await screen.findByText(/restart it with the desktop first/)).toBeInTheDocument();
  });

  it("hides the Jerv item when its state can't be read", async () => {
    vi.spyOn(api, "coderJervDesktop").mockRejectedValue(new Error("down"));
    render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    await waitFor(() => expect(api.coderJervDesktop).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.queryByRole("menuitem", { name: /Jerv/ })).toBeNull();
  });

  it("has a Desktop tab only while the session has the desktop", async () => {
    const ticket = vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    const { unmount } = render(
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />,
    );
    expect(screen.queryByRole("tab", { name: /Desktop/ })).toBeNull();
    unmount();
    render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    // Not dialed until the tab is opened: a viewer is one of two slots.
    expect(ticket).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("tab", { name: /Desktop/ }));
    expect(await screen.findByTitle("Session desktop")).toBeInTheDocument();
    expect(ticket).toHaveBeenCalledWith("s1");
  });

  it("splits Desktop and Terminal over the chat while running, the chat alone on Chat", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    const { container } = render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    expect(await screen.findByText("Find the loop")).toBeInTheDocument();
    const stage = container.querySelector(".coder-stage") as HTMLElement;
    const chat = container.querySelector(".coder-split-chat") as HTMLElement;
    expect(stage).not.toHaveClass("coder-split");

    fireEvent.click(screen.getByRole("tab", { name: /Desktop/ }));
    const frame = await screen.findByTitle("Session desktop");
    expect(stage).toHaveClass("coder-split");
    expect(frame.closest(".coder-split-top")).not.toBeNull();
    // The reasoning and the composer stay in view under the desktop.
    expect(chat).toBeVisible();
    expect(screen.getByText("Find the loop")).toBeVisible();
    expect(screen.getByPlaceholderText("Tell the coder…")).toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "Terminal" }));
    await waitFor(() => expect(sockets).toHaveLength(1));
    expect(stage).toHaveClass("coder-split");
    expect(chat).toBeVisible();
    expect(screen.queryByTitle("Session desktop")).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
    expect(stage).not.toHaveClass("coder-split");
    expect(chat).toBeVisible();
  });

  it("shows Start again in the Desktop tab of a stopped session", async () => {
    render(
      <CoderSessionScreen
        initial={row({ state: "stopped", desktop: true })}
        onClose={vi.fn()}
        fbDeps={deps()}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: /Desktop/ }));
    // The chat's and the terminal's copies are hidden with their tabs.
    expect(screen.getAllByRole("button", { name: /Start again/ })).toHaveLength(1);
  });

  it("leaves the Desktop tab once a restart drops the desktop", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    vi.spyOn(api, "coderStop").mockResolvedValue(row({ state: "stopped", desktop: true }));
    vi.spyOn(api, "coderStart").mockResolvedValue(row({ state: "creating", desktop: false }));
    render(
      <CoderSessionScreen initial={row({ desktop: true })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("tab", { name: /Desktop/ }));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Restart without the desktop/ }));
    await waitFor(() => expect(screen.queryByRole("tab", { name: /Desktop/ })).toBeNull());
    expect(screen.getByRole("tab", { name: /Chat/ })).toHaveAttribute("aria-selected", "true");
  });

  it("offers no restart for a session that is not running", async () => {
    render(
      <CoderSessionScreen initial={row({ state: "creating" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.queryByRole("menuitem", { name: /Restart/ })).toBeNull();
  });

  it("stops from the ⋯ menu, where Download changes is not built yet", async () => {
    const stop = vi.spyOn(api, "coderStop").mockResolvedValue(row({ state: "stopped" }));
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.getByRole("menuitem", { name: /Download changes/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("menuitem", { name: /Stop/ }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("s1"));
    expect((await screen.findAllByText(/Stopped · the disk is kept/))[0]).toBeInTheDocument();
  });

  it("deletes only after a confirm that says the disk is erased", async () => {
    const del = vi.spyOn(api, "coderDelete").mockResolvedValue(row({ state: "deleting" }));
    const onClose = vi.fn();
    render(<CoderSessionScreen initial={row()} onClose={onClose} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Delete/ }));
    expect(screen.getByText(/erases the session's disk/)).toBeInTheDocument();
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("s1"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it("changes the network mode from the chip's sheet", async () => {
    const patch = vi
      .spyOn(api, "coderSetNetwork")
      .mockResolvedValue({ ...row({ network_mode: "off" }), tunnels_cut: 2 });
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("button", { name: "Network: Code" }));
    fireEvent.click(screen.getByRole("button", { name: /Off Model only/ }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("s1", "off"));
    expect(await screen.findByText("Cut 2 open downloads.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Network: Off" })).toBeInTheDocument();
  });

  it("shows a refused network change verbatim", async () => {
    vi.spyOn(api, "coderSetNetwork").mockRejectedValue(
      new ApiError(503, "the network mode was not applied"),
    );
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("button", { name: "Network: Code" }));
    fireEvent.click(screen.getByRole("button", { name: /Web Any public site/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the network mode was not applied");
  });

  it("dials the relay's pty only while running, and names a refusal close", async () => {
    render(<CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Terminal" }));
    await waitFor(() => expect(sockets).toHaveLength(1));
    expect(sockets[0]?.url).toMatch(/\/api\/coder\/sessions\/s1\/pty$/);
    act(() => sockets[0]?.onclose?.({ code: 4429 }));
    expect(await screen.findByText(/Too many terminals/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
    await waitFor(() => expect(sockets).toHaveLength(2));
  });

  it("mounts no terminal for a stopped session", async () => {
    render(
      <CoderSessionScreen initial={row({ state: "stopped" })} onClose={vi.fn()} fbDeps={deps()} />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Terminal" }));
    await screen.findAllByText(/Stopped · the disk is kept/);
    expect(sockets).toHaveLength(0);
    // A stopped session's Preview offers Start again, and asks the api nothing.
    const state = vi.spyOn(api, "coderPreview");
    fireEvent.click(screen.getByRole("tab", { name: /Preview/ }));
    expect(screen.getAllByRole("button", { name: /Start again/ })).toHaveLength(1);
    expect(state).not.toHaveBeenCalled();
  });

  it("splits Preview over the chat, and its expand button sets the chat aside", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue({
      on: true,
      port: 5173,
      available: true,
      listening: [5173],
    });
    vi.spyOn(api, "coderPreviewOn").mockResolvedValue({
      on: true,
      port: 5173,
      host: "0123456789abcdef-coder.box.example",
      enter_url: "https://0123456789abcdef-coder.box.example/.jbrain-preview/enter?t=x",
    });
    const { container } = render(
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={deps()} />,
    );
    expect(await screen.findByText("Find the loop")).toBeInTheDocument();
    const stage = container.querySelector(".coder-stage") as HTMLElement;
    const chat = container.querySelector(".coder-split-chat") as HTMLElement;
    fireEvent.click(screen.getByRole("tab", { name: /Preview/ }));
    const frame = await screen.findByTitle("Session preview");
    expect(stage).toHaveClass("coder-split");
    expect(frame.closest(".coder-split-top")).not.toBeNull();
    expect(chat).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Full height" }));
    expect(chat).not.toBeVisible();
    expect(frame.closest(".coder-split-full")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show the chat" }));
    expect(chat).toBeVisible();
    // Leaving the tab gives the chat back even while expanded.
    fireEvent.click(screen.getByRole("button", { name: "Full height" }));
    fireEvent.click(screen.getByRole("tab", { name: "Terminal" }));
    fireEvent.click(screen.getByRole("tab", { name: /Preview/ }));
    await screen.findByTitle("Session preview");
    expect(chat).toBeVisible();
  });
});
