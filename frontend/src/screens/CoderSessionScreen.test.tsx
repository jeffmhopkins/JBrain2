import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentSession, ChatEvent, ChatRequest, TranscriptTurn } from "../agent/types";
import { ApiError, api } from "../api/client";
import type { CoderSession, CoderSessionDetail } from "../coder/types";
import { stubFullBrainDeps } from "../test/agentStubs";
import { CoderSessionScreen, SESSION_POLL_MS } from "./CoderSessionScreen";

// xterm draws on a canvas jsdom does not have; a stand-in lets the terminal pane mount and
// dial its socket. The byte and resize wiring is unit-tested in jcode/terminal.test.ts.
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
  sockets.length = 0;
  vi.stubGlobal("WebSocket", FakeWS);
  // The composer's context meter reads the compaction levels.
  vi.spyOn(api, "getSettings").mockResolvedValue({} as never);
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
      <CoderSessionScreen initial={row()} onClose={vi.fn()} fbDeps={d} />,
    );
    expect(await screen.findByText("Find the loop")).toBeInTheDocument();
    expect(d.getTranscript).toHaveBeenCalledWith("chat-1");
    expect(screen.getByText("in progress")).toBeInTheDocument();
    // The plan line over the composer keeps it in reach once the card scrolls away.
    const line = screen.getByRole("button", { name: /^Plan/ });
    expect(line).toHaveTextContent("Add a test");
    expect(line).toHaveTextContent("1 of 3 done");
    fireEvent.click(line);
    expect(await screen.findByRole("dialog", { name: "Plan" })).toBeInTheDocument();
    expect(screen.getAllByText("Run the suite")).toHaveLength(2);
    // The plan is read-only: nothing to approve.
    expect(screen.queryByRole("button", { name: /approve/i })).toBeNull();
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
    expect(container.querySelector(".seg-row")).toBeNull();
    expect(screen.queryByLabelText("Attach files")).toBeNull();
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "add a test" } });
    fireEvent.click(screen.getByLabelText("Send"));
    await waitFor(() => expect(chat).toHaveBeenCalled());
    expect(chat.mock.calls[0]?.[0]).toMatchObject({ session_id: "chat-1", message: "add a test" });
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
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1"));
    expect((await screen.findAllByText(/Starting the sandbox/))[0]).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SESSION_POLL_MS + 10);
    });
    expect(container.querySelector(".omnibox")).not.toBeNull();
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
    expect(screen.getByRole("tab", { name: /Preview/ })).toBeDisabled();
  });
});
