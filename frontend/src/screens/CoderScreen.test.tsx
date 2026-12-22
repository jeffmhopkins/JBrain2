import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { CoderSession } from "../coder/types";
import { CoderScreen, LIST_POLL_MS } from "./CoderScreen";

// The session screen stacks over the list; this suite is about the list, so it is stubbed
// (it has its own suite, with the transcript and the terminal).
vi.mock("./CoderSessionScreen", () => ({
  CoderSessionScreen: ({ initial }: { initial: CoderSession }) => <div>opened {initial.sid}</div>,
}));

function row(over: Partial<CoderSession> = {}): CoderSession {
  const now = new Date().toISOString();
  return {
    sid: "s1",
    owner_id: "o",
    session_id: "c1",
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

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("CoderScreen (list)", () => {
  it("lists today's sessions with state, network mode and Start again for a stopped one", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([
      row(),
      row({ sid: "s2", state: "stopped", network_mode: "web", stopped_reason: "idle for 4 h" }),
      row({ sid: "s3", state: "lost", repo_url: "https://github.com/lumen/site" }),
    ]);
    render(<CoderScreen onClose={vi.fn()} />);
    expect(await screen.findAllByText("acme/widgets")).toHaveLength(2);
    expect(screen.getByText("running")).toBeInTheDocument();
    expect(screen.getByText("Web")).toBeInTheDocument();
    expect(screen.getByText("idle for 4 h")).toBeInTheDocument();
    // Only a stopped session starts again; a lost one has nothing to start from here.
    expect(screen.getAllByRole("button", { name: "Start again" })).toHaveLength(1);
  });

  it("carries the box vitals in its header, opening the Vitals screen", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([]);
    const onOpenVitals = vi.fn();
    render(<CoderScreen onClose={vi.fn()} onOpenVitals={onOpenVitals} />);
    fireEvent.click(await screen.findByRole("button", { name: /^Box vitals/ }));
    expect(onOpenVitals).toHaveBeenCalled();
  });

  it("splits Today from Older and hides deleted rows", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([
      row(),
      row({
        sid: "old",
        repo_url: "https://github.com/a/old",
        last_owner_activity_at: "2020-01-01T00:00:00Z",
      }),
      row({ sid: "gone", repo_url: "https://github.com/a/gone", state: "deleted" }),
    ]);
    render(<CoderScreen onClose={vi.fn()} />);
    await screen.findByText("acme/widgets");
    expect(screen.queryByText("a/old")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Older" }));
    expect(screen.getByText("a/old")).toBeInTheDocument();
    expect(screen.queryByText("a/gone")).toBeNull();
  });

  it("creates a session from the sheet with the typed repo as https", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([]);
    const create = vi
      .spyOn(api, "coderCreate")
      .mockResolvedValue(
        row({ sid: "new", state: "creating", repo_url: "https://github.com/me/new" }),
      );
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText("+ New session"));
    expect(
      screen.getByText("Don't paste secrets here — the sandbox is untrusted.", { exact: false }),
    ).toBeInTheDocument();
    expect(screen.getByText("The model Gufo serves")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Repository"), {
      target: { value: "github.com/me/new" },
    });
    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "dev" } });
    fireEvent.click(within(screen.getByLabelText("Network")).getByRole("button", { name: "Off" }));
    expect(screen.getByText(/Nothing the sandbox asks for leaves the box/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start session" }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({
        repo_url: "https://github.com/me/new",
        branch: "dev",
        network_mode: "off",
        extra_hosts: [],
        desktop: false,
      }),
    );
    expect(await screen.findByText("me/new")).toBeInTheDocument();
    expect(screen.getByText("starting")).toBeInTheDocument();
  });

  it("starts a session with no repo, as an empty workspace", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([]);
    const create = vi
      .spyOn(api, "coderCreate")
      .mockResolvedValue(row({ sid: "new", state: "creating", repo_url: "" }));
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText("+ New session"));
    fireEvent.click(screen.getByRole("button", { name: "Start session" }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({
        repo_url: "",
        branch: "main",
        network_mode: "code",
        extra_hosts: [],
        desktop: false,
      }),
    );
    expect(await screen.findByText("Empty workspace")).toBeInTheDocument();
  });

  it("asks for the desktop when it is switched on", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([]);
    const create = vi
      .spyOn(api, "coderCreate")
      .mockResolvedValue(row({ sid: "new", state: "creating", desktop: true }));
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText("+ New session"));
    const desktop = screen.getByLabelText("Desktop");
    expect(within(desktop).getByRole("button", { name: "Off" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(desktop).getByRole("button", { name: "On" }));
    expect(screen.getByText(/Chromium the agent can see and click/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start session" }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(expect.objectContaining({ desktop: true })),
    );
  });

  it("refuses a non-https repo before asking the api", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([]);
    const create = vi.spyOn(api, "coderCreate");
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText("+ New session"));
    fireEvent.change(screen.getByLabelText("Repository"), {
      target: { value: "http://x.org/a/b" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start session" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Public https repos only");
    expect(create).not.toHaveBeenCalled();
  });

  it("names the model a live session holds, and shows the api's refusal as it said it", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([row({ model: "Qwen4" })]);
    vi.spyOn(api, "coderCreate").mockRejectedValue(
      new ApiError(409, "session s1 holds Qwen4; one model at a time"),
    );
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText("+ New session"));
    expect(screen.getByText(/acme\/widgets already holds Qwen4/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Repository"), {
      target: { value: "https://github.com/me/new" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start session" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "session s1 holds Qwen4; one model at a time",
    );
  });

  it("starts a stopped session again, and shows a refusal verbatim", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([row({ state: "stopped" })]);
    const start = vi.spyOn(api, "coderStart").mockResolvedValueOnce(row({ state: "creating" }));
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start again" }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1"));
    expect(await screen.findByText("starting")).toBeInTheDocument();
  });

  it("shows a refused start's detail", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([row({ state: "stopped" })]);
    vi.spyOn(api, "coderStart").mockRejectedValue(
      new ApiError(409, "Coder needs the on-box engine"),
    );
    render(<CoderScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Coder needs the on-box engine");
  });

  it("polls while a session is starting, and stops once it settles", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const list = vi
      .spyOn(api, "coderSessions")
      .mockResolvedValueOnce([row({ state: "creating" })])
      .mockResolvedValue([row()]);
    render(<CoderScreen onClose={vi.fn()} />);
    await screen.findByText("starting");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LIST_POLL_MS + 10);
    });
    expect(await screen.findByText("running")).toBeInTheDocument();
    const calls = list.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LIST_POLL_MS * 3);
    });
    expect(list.mock.calls.length).toBe(calls);
  });

  it("keeps its rows, and keeps polling, through a failed poll", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const list = vi
      .spyOn(api, "coderSessions")
      .mockResolvedValueOnce([row({ state: "creating" })])
      .mockRejectedValueOnce(new ApiError(502, "the api blinked"))
      .mockResolvedValue([row()]);
    render(<CoderScreen onClose={vi.fn()} />);
    await screen.findByText("starting");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LIST_POLL_MS + 10);
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("the api blinked");
    expect(screen.getByText("starting")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LIST_POLL_MS + 10);
    });
    expect(await screen.findByText("running")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(list.mock.calls.length).toBe(3);
  });

  it("opens a session over the list", async () => {
    vi.spyOn(api, "coderSessions").mockResolvedValue([row()]);
    render(<CoderScreen onClose={vi.fn()} />);
    const name = await screen.findByText("acme/widgets");
    fireEvent.click(name);
    expect(screen.getByText("opened s1")).toBeInTheDocument();
  });

  it("says when Coder is not available on this box", async () => {
    vi.spyOn(api, "coderSessions").mockRejectedValue(
      new ApiError(503, "Coder is not available on this box"),
    );
    render(<CoderScreen onClose={vi.fn()} />);
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Coder is not available on this box")).toBeInTheDocument();
  });
});
