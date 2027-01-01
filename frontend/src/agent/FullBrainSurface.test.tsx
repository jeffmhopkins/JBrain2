import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, onTestFinished, vi } from "vitest";
import { ApiError, type ModelLoad, api } from "../api/client";
import { deleteNote } from "./ChatPanel";
import {
  AgentStatusLine,
  CoderTerminal,
  FullBrainSurface,
  renderProgress,
  resolveSelectionClamp,
  selectScope,
  sendWhenFree,
} from "./FullBrainSurface";
import type { AgentStatus } from "./status";
import { type ToolStep, stepLabel, toolStep } from "./toolSummary";
import type {
  AgentSession,
  ChatEvent,
  ChatRelay,
  ChatRequest,
  ProposalDetail,
  SessionPolicy,
  TranscriptTurn,
} from "./types";
import { type ConvMode, type FullBrainDeps, useFullBrain } from "./useFullBrain";

function session(over: Partial<AgentSession> = {}): AgentSession {
  return {
    id: "s1",
    title: "Recap",
    status: "active",
    agent: "curator",
    domain_scopes: ["general"],
    subject_ids: [],
    created_at: "2026-06-12T00:00:00Z",
    last_active_at: "2026-06-12T00:00:00Z",
    ...over,
  };
}

async function* noChat(_body: ChatRequest): AsyncGenerator<ChatEvent> {}

function deps(over: Partial<FullBrainDeps> = {}): FullBrainDeps {
  return {
    listSessions: vi.fn(async () => [session()]),
    createSession: vi.fn(async () => session({ id: "new" })),
    chat: noChat,
    chatResume: async function* () {},
    sessionLiveRun: vi.fn(async () => null),
    cancelChatRun: vi.fn(async () => {}),
    stopChatHelper: vi.fn(async () => {}),
    getTranscript: vi.fn(async () => []),
    renameSession: vi.fn(async () => {}),
    deleteSession: vi.fn(async () => {}),
    archiveSession: vi.fn(async () => {}),
    unarchiveSession: vi.fn(async () => {}),
    rescopeSession: vi.fn(async () => {}),
    uploadChatAttachment: vi.fn(async (_sid: string, file: File) => ({
      id: `att-${file.name}`,
      filename: file.name,
      media_type: file.type,
      size_bytes: file.size,
    })),
    getChatCapabilities: vi.fn(async () => ({
      supports_vision: true,
      can_analyze_images: false,
      context_window: 262144,
    })),
    ...over,
  };
}

// The omnibox stands in as the external composer the home screen provides.
function Harness({
  d,
  onOpenNote,
  onOpenEntity,
  files,
  readAloud,
  modelLoad,
  mode = "fullbrain",
  backdrop,
}: {
  backdrop?: { url: string; dim: number; shuffle?: () => void } | null;
  d: FullBrainDeps;
  onOpenNote?: (id: string) => void;
  onOpenEntity?: (id: string) => void;
  files?: File[];
  readAloud?:
    | {
        playing: string | null;
        autoPlay: boolean;
        onToggle: (key: string, markdown: string) => void;
        onToggleAuto: () => void;
      }
    | undefined;
  modelLoad?: ModelLoad | null;
  /** Which tab hosts the conversation — `research` for a jerv session. */
  mode?: ConvMode;
}) {
  const fb = useFullBrain(mode, d);
  const [text, setText] = useState("");
  return (
    <>
      <FullBrainSurface
        fb={fb}
        onOpenNote={onOpenNote}
        onOpenEntity={onOpenEntity}
        // The turn-level tests don't exercise the report player's story playback.
        readAloud={readAloud && { playSections: vi.fn(), progress: null, ...readAloud }}
        modelLoad={modelLoad}
        backdrop={backdrop}
      />
      <input aria-label="Composer" value={text} onChange={(e) => setText(e.target.value)} />
      <button type="button" onClick={() => fb.send(text, files ? { files } : undefined)}>
        send
      </button>
      {/* The composer affordances the home screen wires to the hook: Stop aborts the
          live turn, and the context meter reads `fb.usage`. */}
      <button type="button" onClick={() => fb.stop()}>
        stop
      </button>
      <button type="button" onClick={() => void fb.sendMidTurn(text)}>
        send now
      </button>
      <span data-testid="busy">{String(fb.busy)}</span>
      <span data-testid="usage">{fb.usage ? `${fb.usage.used}/${fb.usage.window}` : "none"}</span>
      <span data-testid="usage-base">{fb.usage ? String(fb.usage.base) : "none"}</span>
      {/* The lateral-panel affordances the home screen provides (top bar tap and
          the omnibox swipe live there); the surface itself no longer swipes. */}
      <button type="button" onClick={() => fb.setPanel("sessions")}>
        open-sessions
      </button>
      <button type="button" onClick={() => fb.setPanel("artifacts")}>
        open-artifacts
      </button>
      <button type="button" onClick={() => fb.backToParent()}>
        back
      </button>
    </>
  );
}

/** A scroll the reader makes: their finger is on the chat while it moves. */
function readerScroll(chat: HTMLElement, top: number): void {
  fireEvent.touchStart(chat);
  chat.scrollTop = top;
  fireEvent.scroll(chat);
  fireEvent.touchEnd(chat);
}

describe("FullBrainSurface", () => {
  it("lays the theme's background over its picture at the theme's darkness", async () => {
    const d = deps({ listSessions: vi.fn(async () => []) });
    const { container, rerender } = render(
      <Harness d={d} backdrop={{ url: "/api/images/generated/p1", dim: 70 }} />,
    );
    const shell = container.querySelector(".fb-shell") as HTMLElement;
    expect(shell).toHaveClass("has-bg");
    const pic = shell.querySelector<HTMLElement>(".fb-bgl-pic");
    expect(pic?.style.getPropertyValue("--bg-dim")).toBe("70%");
    expect(pic?.style.backgroundImage).toContain('url("/api/images/generated/p1")');
    rerender(<Harness d={d} backdrop={null} />);
    expect(shell).not.toHaveClass("has-bg");
    expect(shell.querySelector(".fb-bgl")).toBeNull();
  });

  it("gives the chat another picture on a long-press of its bare background", () => {
    vi.useFakeTimers();
    try {
      const shuffle = vi.fn();
      const d = deps({ listSessions: vi.fn(async () => []) });
      const { container } = render(
        <Harness d={d} backdrop={{ url: "/api/images/generated/p1", dim: 70, shuffle }} />,
      );
      const shell = container.querySelector(".fb-shell") as HTMLElement;
      const down = { isPrimary: true, button: 0, clientX: 50, clientY: 50 };
      // A tap is not a long-press.
      fireEvent.pointerDown(shell, down);
      act(() => vi.advanceTimersByTime(200));
      fireEvent.pointerUp(shell);
      act(() => vi.advanceTimersByTime(600));
      expect(shuffle).not.toHaveBeenCalled();
      // A finger that moves is scrolling.
      fireEvent.pointerDown(shell, down);
      fireEvent.pointerMove(shell, { clientX: 50, clientY: 80 });
      act(() => vi.advanceTimersByTime(600));
      expect(shuffle).not.toHaveBeenCalled();
      // A touch scroll cancels the press.
      fireEvent.pointerDown(shell, down);
      fireEvent.pointerCancel(shell);
      act(() => vi.advanceTimersByTime(600));
      expect(shuffle).not.toHaveBeenCalled();
      // A press inside a panel is the panel's.
      fireEvent.pointerDown(shell.querySelector(".panel.left") as HTMLElement, down);
      act(() => vi.advanceTimersByTime(600));
      expect(shuffle).not.toHaveBeenCalled();
      // Held still on the background: a new picture.
      fireEvent.pointerDown(shell, down);
      act(() => vi.advanceTimersByTime(600));
      expect(shuffle).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("opens the Sessions panel when there is no active session", async () => {
    render(<Harness d={deps({ listSessions: vi.fn(async () => []) })} />);
    await waitFor(() => expect(document.querySelector(".panel.left.open")).toBeInTheDocument());
    expect(screen.getByText(/Choose a session to start/)).toBeInTheDocument();
  });

  it("replays the active session's stored transcript on open", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "remind me?", tools: [] },
        {
          role: "assistant",
          content: "Here is the recap.",
          tools: [
            {
              id: "c1",
              name: "search",
              ok: true,
              sources: [{ note_id: "n1", domain: "general", snippet: "the note" }],
            },
          ],
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    await waitFor(() => expect(screen.getByText("remind me?")).toBeInTheDocument());
    expect(screen.getByText("Here is the recap.")).toBeInTheDocument();
    // The persisted tool sources rebuild the bubble's "Worked" disclosure.
    expect(document.querySelector(".fb-act-work")?.textContent).toContain("1 source");
    expect(getTranscript).toHaveBeenCalledWith("s1");
  });

  it("splits jerv's turn where it read a mid-turn message, the message between", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "launch news?", tools: [] },
        {
          role: "assistant",
          content: "Four helpers are on it. Stopping them now.",
          tools: [
            { id: "c1", name: "web_search", ok: true, sources: [], text_offset: 23 },
            {
              id: "c2",
              name: "wait_subagents",
              ok: true,
              sources: [],
              text_offset: 23,
              owner_notes: [{ id: "n1", text: "stop all the helpers", sent_at: 10, read_at: 12 }],
            },
            { id: "c3", name: "stop_helper", ok: true, sources: [], text_offset: 42 },
          ],
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => expect(screen.getByText("stop all the helpers")).toBeInTheDocument());
    const order = Array.from(document.querySelectorAll(".fb-chat .bubble"), (b) =>
      b.classList.contains("midturn") ? "note" : (b.textContent ?? ""),
    );
    const head = order.findIndex((t) => t.includes("Four helpers are on it."));
    const note = order.indexOf("note");
    const tail = order.findIndex((t) => t.includes("Stopping them now."));
    expect(head).toBeGreaterThanOrEqual(0);
    expect(note).toBeGreaterThan(head);
    expect(tail).toBeGreaterThan(note);
    expect(order[head]).not.toContain("Stopping them now.");
  });

  it("draws a stored helper's chat as its talk with jerv, and a later ask as a plain turn", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "Find the 100m record.", tools: [] },
        {
          role: "assistant",
          content: "Bolt, 9.58.",
          reasoning: "Plan the search.",
          tools: [
            {
              id: "c1",
              name: "ask_jerv",
              ok: true,
              args: { question: "Indoor too?" },
              sources: [],
              reasoning_offset: 16,
            },
          ],
        },
        { role: "user", content: "And the women's?", tools: [] },
        { role: "assistant", content: "Flo-Jo, 10.49.", tools: [] },
      ],
    );
    render(
      <Harness
        d={deps({
          getTranscript,
          listSessions: vi.fn(async () => [
            session({ id: "k1", title: "100m", parent_session_id: "s1" }),
            session(),
          ]),
        })}
      />,
    );
    await waitFor(() => expect(screen.getByText("Flo-Jo, 10.49.")).toBeInTheDocument());
    expect(screen.getByText("jerv's brief").closest(".fb-hs")).toHaveTextContent(
      "Find the 100m record.",
    );
    expect(screen.getByText("asked jerv").closest(".fb-hs")).toHaveTextContent("Indoor too?");
    expect(screen.getByText("Plan the search.")).toHaveClass("fb-hw-trace");
    // The owner's own later question is his, not jerv's.
    expect(screen.getByText("And the women's?").closest(".fb-hs")).toBeNull();
    expect(screen.getAllByText("jerv's brief")).toHaveLength(1);
  });

  it("draws an owner message's quote inside the top of his own bubble", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "Where is the portal?", tools: [], seq: 1 },
        { role: "assistant", content: "At X -5, Z 5.", tools: [], seq: 2 },
        {
          role: "user",
          content: "Testing the quotes",
          tools: [],
          seq: 3,
          meta: {
            refs: [{ kind: "quote", role: "assistant", seq: 2, at: null, excerpt: "At X -5" }],
          },
        },
        { role: "assistant", content: "Quotes work.", tools: [], seq: 4 },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => expect(screen.getByText("Quotes work.")).toBeInTheDocument());
    const hook = screen.getByText("At X -5").closest(".msgref-hooks");
    expect(hook).toHaveClass("in-bubble");
    expect(hook?.closest(".bubble.me")).toHaveTextContent("Testing the quotes");
  });

  it("draws the continuing-plan divider above an auto-continued step only", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "make the video", tools: [] },
        { role: "assistant", content: "Plan drafted.", tools: [] },
        {
          role: "assistant",
          content: "Song rendered.",
          tools: [],
          continuation: { step: 5, of: 9 },
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => expect(screen.getByText("Song rendered.")).toBeInTheDocument());
    const dividers = [...document.querySelectorAll(".fb-plan-continue")];
    expect(dividers).toHaveLength(1);
    expect(dividers[0]?.textContent).toContain("Continuing plan · step 5 of 9");
    // It sits directly above the step's bubble, not the owner's turn or the first answer.
    expect(dividers[0]?.nextElementSibling?.textContent).toContain("Song rendered.");
  });

  it("draws a reminder divider above the turn a reminder started", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "check in hourly", tools: [] },
        { role: "assistant", content: "Set five.", tools: [] },
        {
          role: "assistant",
          content: "Weather is GO.",
          tools: [],
          continuation: { reminder: "Hourly update", fire_at: new Date().toISOString() },
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => expect(screen.getByText("Weather is GO.")).toBeInTheDocument());
    const [divider, ...rest] = [...document.querySelectorAll(".fb-reminder-off")];
    expect(rest).toHaveLength(0);
    expect(divider?.textContent).toMatch(/^Reminder went off · .+ · Hourly update$/);
    expect(divider?.textContent).not.toContain("Continuing plan");
    expect(divider?.nextElementSibling?.textContent).toContain("Weather is GO.");
  });

  it("draws a future-task divider, not a plan step, above the turn a future task started", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "check the renewal next week", tools: [] },
        {
          role: "assistant",
          content: "It moved to approved.",
          tools: [],
          continuation: { future_task: "Check the renewal", fire_at: new Date().toISOString() },
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => expect(screen.getByText("It moved to approved.")).toBeInTheDocument());
    const [divider, ...rest] = [...document.querySelectorAll(".fb-future-task-ran")];
    expect(rest).toHaveLength(0);
    expect(divider?.textContent).toMatch(/^Future task ran · .+ · Check the renewal$/);
    expect(document.body.textContent).not.toContain("Continuing plan");
  });

  it("shows a code_run step's view INSTEAD of repeating it as prose", async () => {
    // Found by rendering the real app, not by a test: the step drew its `code_run` view and
    // then the fixed cascade printed the model-facing summary underneath it — the same
    // stdout and the same result a second time, in prose, directly under the view that had
    // just shown them structurally. The raw payload stays behind "what the agent sent",
    // which is where DESIGN.md puts it ("a step's arguments are not its result").
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "what does it total?", tools: [] },
        {
          role: "assistant",
          content: "It totals $2,917.80.",
          tools: [
            {
              id: "c1",
              name: "run_python",
              ok: true,
              sources: [],
              args: { code: "running" },
              result_brief: "Decimal('2917.80')",
              summary: "stdout:\n729.45\nresult: Decimal('2917.80')",
              view: {
                view: "code_run",
                surface: "inline",
                data: {
                  language: "python",
                  code: "running",
                  stdout: "729.45\n",
                  result: "Decimal('2917.80')",
                  ok: true,
                },
                refs: [],
              },
            },
          ],
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    await waitFor(() => expect(screen.getByText("It totals $2,917.80.")).toBeInTheDocument());
    fireEvent.click(document.querySelector(".fb-act-work") as Element);
    fireEvent.click(await screen.findByText("Ran a computation"));
    // Scoped to the step's DETAIL: the answer also appears on the collapsed row's ledger
    // cell, which is the point of W1 and not a duplicate of anything.
    const detail = document.querySelector(".fb-step-detail") as HTMLElement;
    await waitFor(() => expect(within(detail).getAllByText("Decimal('2917.80')")).toHaveLength(1));
    expect(within(detail).queryByText(/^stdout:/)).not.toBeInTheDocument();
  });

  it("replays a turn's proposal and entity chips, not just its note sources", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "who am i?", tools: [] },
        {
          role: "assistant",
          content: "You are Jeff Hopkins.",
          tools: [
            {
              id: "c1",
              name: "find_entity",
              ok: true,
              sources: [],
              proposal: { proposal_id: "p1", kind: "wiki-restructure" },
              entities: [
                { kind: "entity", entity_id: "e1", label: "Jeff Hopkins", domain: "general" },
              ],
            },
          ],
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    // The staged-proposal chip survives the reopen (it lives on the tool-use face).
    expect(await screen.findByRole("button", { name: /Review proposal/ })).toBeInTheDocument();
    // The entity links inline in the replayed answer (its name appears in prose);
    // the same entity is also reachable as a chip inside its Worked step.
    const links = await screen.findAllByRole("button", { name: "Jeff Hopkins" });
    expect(links.some((b) => b.classList.contains("md-entity"))).toBe(true);
    expect(links.some((b) => b.classList.contains("entity-chip"))).toBe(true);
  });

  // D3 of AGENT_INGEST_CONVERSATION_PLAN: every tool call is visible as a step,
  // EXPANDABLE to what changed — and it renders from the PERSISTED TURN, so a
  // conversation reopened days later (no event stream) says exactly what it said live.
  it("replays a graph write on reopen: the step names it, and expands to what changed", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "[CAPTURED NOTE] Started 10mg Tuesday.", tools: [] },
        {
          role: "assistant",
          content: "Recorded.",
          tools: [
            {
              id: "c1",
              name: "assert_fact",
              ok: true,
              sources: [],
              facts: [
                {
                  fact_id: "f1",
                  label: "Me takes lisinopril 10mg",
                  domain: "health",
                  status: "written",
                  predicate: "takes",
                  value: "lisinopril 10mg",
                },
              ],
            },
          ],
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.click(await screen.findByRole("button", { name: /Worked/ }));

    // The collapsed row names the write AND its domain in words — no tap needed to
    // see that a health fact was written.
    const row = await screen.findByRole("button", { name: /Recorded what the note says/ });
    expect(row).toHaveTextContent("1 recorded · health");
    // Expanding it shows what changed.
    fireEvent.click(row);
    expect(screen.getByText("entities modified")).toBeInTheDocument();
    expect(screen.getByText("lisinopril 10mg")).toBeInTheDocument();
  });

  it("replays a turn's tool view (e.g. a list_card)", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "my groceries?", tools: [] },
        {
          role: "assistant",
          content: "Here's your list.",
          tools: [
            {
              id: "c1",
              name: "read_list",
              ok: true,
              sources: [],
              view: {
                view: "list_card",
                surface: "inline",
                data: {
                  list_id: "L1",
                  title: "Groceries",
                  items: [{ id: "a", body: "eggs", checked: false }],
                },
                refs: [],
              },
            },
          ],
        },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    // The persisted list_card view rebuilds on reopen.
    expect(await screen.findByText("Groceries")).toBeInTheDocument();
    expect(screen.getByText("eggs")).toBeInTheDocument();
  });

  // A plan never shows inline: a draft is approved in the plan pop-up and a working plan lives
  // behind the composer pill (owner, 2026-12-15).
  const planTurn = (status = "not_approved"): TranscriptTurn[] => [
    { role: "user", content: "make a plan", tools: [] },
    {
      role: "assistant",
      content: "Here's the plan.",
      tools: [
        {
          id: "c1",
          name: "plan",
          ok: true,
          sources: [],
          view: {
            view: "plan_card",
            surface: "inline",
            data: { plan_id: "p1", session_id: "s1", body: "# Trip\n- [ ] book", status },
            refs: [],
          },
        },
      ],
    },
  ];

  it("never shows a plan inline, not even a draft awaiting approval", async () => {
    vi.spyOn(api, "getPlan").mockRejectedValue(new Error("offline"));
    render(
      <Harness
        d={deps({
          listSessions: vi.fn(async () => [session({ plan_status: "not_approved" })]),
          getTranscript: vi.fn(async () => planTurn()),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("Here's the plan.")).toBeInTheDocument();
    // The draft is approved in the plan pop-up instead (owner, 2026-12-15).
    expect(document.querySelector(".plan-card")).not.toBeInTheDocument();
  });

  it("names a turn whose only output was a plan instead of leaving its bubble empty", async () => {
    vi.spyOn(api, "getPlan").mockRejectedValue(new Error("offline"));
    const turns = planTurn("approved");
    const answer = turns[1];
    if (answer) answer.content = "";
    render(
      <Harness
        d={deps({
          listSessions: vi.fn(async () => [session({ plan_status: "approved" })]),
          getTranscript: vi.fn(async () => turns),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    const line = await screen.findByText("Wrote a plan", { selector: ".fb-answer-pending" });
    expect(line.closest(".bubble.ai")).not.toBeNull();
  });

  it("doesn't call a task tick or a plan step a written plan", async () => {
    vi.spyOn(api, "getPlan").mockRejectedValue(new Error("offline"));
    const tick = planTurn("in_work");
    const tickAnswer = tick[1];
    if (tickAnswer) {
      tickAnswer.content = "";
      const call = tickAnswer.tools[0];
      if (call) call.name = "update_task";
    }
    const step = planTurn("in_work");
    const stepAnswer = step[1];
    if (stepAnswer) {
      stepAnswer.content = "";
      stepAnswer.continuation = { step: 2, of: 3 };
    }
    render(
      <Harness
        d={deps({
          listSessions: vi.fn(async () => [session({ plan_status: "in_work" })]),
          getTranscript: vi.fn(async () => [...tick, ...step]),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText(/Continuing plan/)).toBeInTheDocument();
    expect(screen.queryByText("Wrote a plan")).toBeNull();
  });

  it("leaves a plan turn that answered in prose as it is", async () => {
    vi.spyOn(api, "getPlan").mockRejectedValue(new Error("offline"));
    render(
      <Harness
        d={deps({
          listSessions: vi.fn(async () => [session({ plan_status: "approved" })]),
          getTranscript: vi.fn(async () => planTurn("approved")),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("Here's the plan.")).toBeInTheDocument();
    expect(screen.queryByText("Wrote a plan")).toBeNull();
  });

  // The owner's mid-turn message cuts the turn where jerv read it; a piece cut while jerv was
  // still thinking had no words of its own and read as a blank reply (owner, 2026-12-22).
  const steeredTurn = (before: string): TranscriptTurn[] => [
    { role: "user", content: "look into it", tools: [] },
    {
      role: "assistant",
      content: `${before}Done after the steer.`,
      tools: [
        {
          id: "c1",
          name: "web_search",
          ok: true,
          sources: [],
          text_offset: before.length,
          owner_notes: [{ id: "n1", text: "focus on the brief", sent_at: 1, read_at: 2 }],
        },
        { id: "c2", name: "web_search", ok: true, sources: [] },
      ],
    },
  ];

  it("marks a piece the owner's message cut before any words as interrupted", async () => {
    render(<Harness d={deps({ getTranscript: vi.fn(async () => steeredTurn("")) })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("focus on the brief")).toBeInTheDocument();
    const line = screen.getByText("Interrupted", { selector: ".fb-answer-pending" });
    expect(line.closest(".bubble.ai")).not.toBeNull();
    // Only the cut piece: the piece after the note answered.
    expect(screen.getAllByText("Interrupted")).toHaveLength(1);
    expect(screen.getByText("Done after the steer.")).toBeInTheDocument();
  });

  it("leaves a cut piece that said something unmarked", async () => {
    render(
      <Harness d={deps({ getTranscript: vi.fn(async () => steeredTurn("Checking now. ")) })} />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("focus on the brief")).toBeInTheDocument();
    expect(screen.getByText(/Checking now\./)).toBeInTheDocument();
    expect(screen.queryByText("Interrupted")).toBeNull();
  });

  it("drops the draft plan_card once the plan is approved: the composer pill carries it", async () => {
    const getPlan = vi.spyOn(api, "getPlan");
    render(
      <Harness
        d={deps({
          listSessions: vi.fn(async () => [session({ plan_status: "approved" })]),
          // The original turn's card was emitted while the plan was still a draft.
          getTranscript: vi.fn(async () => planTurn("not_approved")),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("Here's the plan.")).toBeInTheDocument();
    expect(document.querySelector(".plan-card")).not.toBeInTheDocument();
    expect(getPlan).not.toHaveBeenCalled();
  });

  it("drops a plan_card re-emitted on a continuation step turn", async () => {
    const getPlan = vi.spyOn(api, "getPlan");
    render(
      <Harness
        d={deps({
          listSessions: vi.fn(async () => [session({ plan_status: "in_work" })]),
          // A step turn's tick emits its plan_card while the plan is already `in_work`.
          getTranscript: vi.fn(async () => planTurn("in_work")),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    // The step answer replays, but its plan_card is filtered out — and, being unmounted, it
    // never even polls the plan.
    expect(await screen.findByText("Here's the plan.")).toBeInTheDocument();
    expect(document.querySelector(".plan-card")).not.toBeInTheDocument();
    expect(getPlan).not.toHaveBeenCalled();
  });

  // save_file with show=false keeps the file on the shelf with no card in the chat (owner,
  // 2026-12-21: a report's source pictures needn't each "spam" the chat).
  it("shows a saved file's card unless it was saved to the shelf only", async () => {
    const saved = (id: string, filename: string, extra: Record<string, unknown> = {}) => ({
      id,
      name: "save_file",
      ok: true,
      sources: [],
      view: {
        view: "saved_file",
        surface: "inline" as const,
        data: { attachment_id: id, filename, media_type: "text/csv", ...extra },
        refs: [],
      },
    });
    render(
      <Harness
        d={deps({
          getTranscript: vi.fn(
            async (): Promise<TranscriptTurn[]> => [
              { role: "user", content: "gather sources", tools: [] },
              {
                role: "assistant",
                content: "Gathered them.",
                tools: [saved("a1", "shown.csv"), saved("a2", "quiet.csv", { shelf_only: true })],
              },
            ],
          ),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("Gathered them.")).toBeInTheDocument();
    expect(document.querySelectorAll(".tv-saved")).toHaveLength(1);
    expect(screen.getByText("shown.csv")).toBeInTheDocument();
    expect(screen.queryByText("quiet.csv")).toBeNull();
  });

  it("names a turn whose only output was a save kept off the chat", async () => {
    render(
      <Harness
        d={deps({
          getTranscript: vi.fn(
            async (): Promise<TranscriptTurn[]> => [
              { role: "user", content: "keep that", tools: [] },
              {
                role: "assistant",
                content: "",
                tools: [
                  {
                    id: "s1",
                    name: "save_file",
                    ok: true,
                    sources: [],
                    view: {
                      view: "saved_file",
                      surface: "inline",
                      data: { attachment_id: "s1", filename: "q.pdf", shelf_only: true },
                      refs: [],
                    },
                  },
                ],
              },
            ],
          ),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    const line = await screen.findByText("Saved to Artifacts", {
      selector: ".fb-answer-pending",
    });
    expect(line.closest(".bubble.ai")).not.toBeNull();
  });

  it("keeps the active session's history when it is re-opened from the list", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "user", content: "kept", tools: [] }],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => expect(screen.getByText("kept")).toBeInTheDocument());

    // Re-open the already-active session from the (in-DOM) sessions list.
    fireEvent.click(document.querySelector(".session-tap") as HTMLElement);

    // Its history must not be blanked, and we don't re-fetch the same id.
    expect(screen.getByText("kept")).toBeInTheDocument();
    expect(getTranscript).toHaveBeenCalledTimes(1);
  });

  it("opens the active session's chat with the panels closed", async () => {
    render(<Harness d={deps()} />);
    await waitFor(() => expect(screen.getByLabelText("Conversation")).toBeInTheDocument());
    // The session name now rides in the top bar (HomeScreen owns it); here the
    // surface just lands on the transcript with no panel pulled in.
    expect(document.querySelector(".panel.left.open")).not.toBeInTheDocument();
  });

  it("opens a new session on an empty column, with no line in the middle", async () => {
    render(<Harness d={deps()} />);
    await waitFor(() => expect(screen.getByLabelText("Conversation")).toBeInTheDocument());
    expect(document.querySelector(".fb-empty")).not.toBeInTheDocument();
    expect(screen.queryByText(/Talk it out/)).not.toBeInTheDocument();
  });

  it("streams an external send into the transcript and folds tools into a Worked line", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "checking" };
      yield { type: "tool_call", id: "c1", name: "search", arguments: { q: "labs" } };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "2 notes" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what labs?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(screen.getByText("checking")).toBeInTheDocument());
    expect(screen.getByText("what labs?")).toBeInTheDocument();
    // The raw "search · …" dump is gone; the tools fold into the inline "Worked"
    // disclosure under the answer.
    expect(screen.queryByText(/search · /)).not.toBeInTheDocument();
    const worked = screen.getByRole("button", { name: /Worked/ });
    expect(worked).toHaveTextContent("1 step");
    expect(worked).toHaveAttribute("aria-expanded", "false");
  });

  it("never echoes the agent's question back inside the owner's own bubble", async () => {
    // The turn text records an answered set as `Q: …/A: …` so the frozen block can read
    // its answers back out (`clarify.owner_turn_text` ↔ `asked.answersFromReply`). That
    // is a storage shape. Rendered verbatim it printed the agent's question a second
    // time on one screen — in the owner's voice, under the card already showing it.
    //
    // Outside a note thread there is no block, and that is exactly why the pairs must
    // not be dropped on the floor here: a turn carrying only pairs renders nothing, so
    // what this asserts is the narrow claim — the LABELS never reach him — plus that a
    // typed aside still does.
    const turn =
      "Q: Which description of Lucy's species is correct?\nA: The color is white" +
      "\n\nand she is not a parrot";
    render(
      <Harness
        d={deps({
          getTranscript: vi.fn(
            async (): Promise<TranscriptTurn[]> => [
              { role: "user", content: turn, tools: [] },
              {
                role: "assistant",
                content: "Both agree — Lucy is a white budgerigar.",
                tools: [],
              },
            ],
          ),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    // The typed aside is his, and survives.
    await waitFor(() =>
      expect(document.querySelector(".bubble.me")?.textContent).toBe("and she is not a parrot"),
    );
    // The question is not re-printed at him, and neither are the channel's own labels.
    expect(screen.queryByText(/Which description of Lucy/)).toBeNull();
    expect(screen.queryByText(/^Q: /)).toBeNull();
    expect(screen.queryByText(/^A: /)).toBeNull();
  });

  it("puts WHAT CHANGED on the face of the turn, with no tap at all", async () => {
    // The owner's report: *"I don't see how it actually added the entity to the database,
    // the conversation kinda looks like after that actually took place?"* The agent said
    // what it had recorded, the graph agreed with it, and the only evidence on screen was
    // a step count behind two taps — the Worked chip, then the step. Prose is a claim;
    // the ledger is the receipt, and it is the one thing on a note turn that has to be
    // there without being found.
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "resolve_entity", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "resolved 2",
        entities: [
          { kind: "entity", entity_id: "e1", label: "Boss", domain: "general", created: true },
          { kind: "entity", entity_id: "e2", label: "Me", domain: "general", created: false },
        ],
      };
      yield { type: "tool_call", id: "c2", name: "close_reading", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c2",
        ok: true,
        summary: "recorded",
        facts: [
          {
            fact_id: "f1",
            label: "Boss is Jeff's dog.",
            domain: "general",
            status: "written",
            outcome: "written",
          },
          {
            fact_id: "f2",
            label: "Jeff lives in the Marina.",
            domain: "general",
            status: "written",
            outcome: "already",
          },
        ],
      };
      yield { type: "text_delta", text: "Recorded that Boss is your dog." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "my dog is Boss" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Visible with the turn — nothing expanded, nothing clicked. (The same sentences are
    // also inside the Worked disclosure, which is why every assertion here is scoped to
    // the card: what is being proved is that they render OUTSIDE it too.)
    await waitFor(() => expect(document.querySelector(".fb-ledger")).not.toBeNull());
    const ledger = document.querySelector(".fb-ledger") as HTMLElement;
    const lines = [...ledger.querySelectorAll(".fb-ledger-txt")].map((n) => n.textContent);
    // The record it MADE is a change to his graph; the one it MATCHED is not. And a fact
    // already on file is left to the summary — a ledger of unchanged facts buries the
    // one line that is news.
    expect(lines).toEqual(["Boss", "Boss is Jeff's dog."]);
    expect(within(ledger).getByText("added")).toBeInTheDocument();
    expect(within(ledger).getByText("recorded")).toBeInTheDocument();

    // The turn's own headline says what landed, not how many steps it took.
    expect(screen.getByRole("button", { name: /Worked/ })).toHaveTextContent("recorded 1 fact");
    // And the activity strip drops its own rule: the ledger card has a border and sits
    // between the answer and the strip, so keeping both stacked two separators a few
    // pixels apart and left the rule orphaned under the card.
    expect(document.querySelector(".fb-act-foot.has-ledger")).not.toBeNull();
  });

  it("keeps the strip's rule on a turn with no ledger, where it is the only break", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: { query: "x" } };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "2 notes" };
      yield { type: "text_delta", text: "Found two." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByText("Found two.")).toBeInTheDocument());
    expect(document.querySelector(".fb-ledger")).toBeNull();
    expect(document.querySelector(".fb-act-foot.has-ledger")).toBeNull();
  });

  it("swaps the live fan for ONE synthesis card on settle (supersedes incremental rosters)", async () => {
    // The fan re-emits the roster as each child settles, then once more as the final
    // result — three subagent_synthesis tool_views for one fan. They must SUPERSEDE (one
    // card), not stack ("1 of 1 / 2 of 2 / 2 of 2", the reported bug).
    const roster = (
      children: { label: string; persona: string; ok: boolean; summary: string }[],
    ): ChatEvent => ({
      type: "tool_view",
      tool_call_id: "sp1",
      view: {
        view: "subagent_synthesis",
        surface: "inline",
        data: { ran: children.length, failed: 0, truncated: false, children },
        refs: [],
      },
    });
    const c1 = { label: "Troutdale News", persona: "research", ok: true, summary: "quiet" };
    const c2 = { label: "Port Saint John News", persona: "research", ok: true, summary: "fest" };
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "Comparing two towns." };
      yield { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: [] } };
      yield {
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: "k1",
        persona: "research",
        label: "Troutdale News",
        depth: 1,
      };
      yield {
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: "k2",
        persona: "research",
        label: "Port Saint John News",
        depth: 1,
      };
      yield {
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: "k1",
        ok: true,
        stop_reason: "end_turn",
        summary: "Troutdale: quiet week.",
        tree_spent: 100,
        tree_budget: 1000,
      };
      yield roster([c1]); // incremental: 1 of 1
      yield {
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: "k2",
        ok: true,
        stop_reason: "end_turn",
        summary: "Port Saint John: festival.",
        tree_spent: 200,
        tree_budget: 1000,
      };
      yield roster([c1, c2]); // incremental: 2 of 2
      yield { type: "tool_result", tool_call_id: "sp1", ok: true, summary: "synthesized" };
      yield roster([c1, c2]); // final: 2 of 2 (duplicate of the last incremental)
      yield { type: "text_delta", text: " Done." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "compare them" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // On settle the live accordion stands down and EXACTLY ONE synthesis card takes over —
    // the three rosters superseded, not stacked.
    await waitFor(() => expect(container.querySelector(".tv-syn")).not.toBeNull());
    expect(container.querySelectorAll(".tv-syn")).toHaveLength(1);
    expect(container.querySelector(".fb-sa")).toBeNull();
    expect(screen.getByText("Troutdale News")).toBeInTheDocument();
  });

  it("draws helpers beside jerv as lanes, then the roster on settle", async () => {
    // A spawn that started helpers returns at once ("N helpers started") while its children
    // still report: lanes show while the turn streams, and on settle the roster
    // card takes over, as for a blocking fan (JERV_HELPERS_PLAN H2).
    let release = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: [] } };
      for (const [id, label] of [
        ["k1", "Pricing"],
        ["k2", "Security"],
        ["k3", "Reviews"],
      ] as const)
        yield {
          type: "subagent_spawned",
          tool_call_id: "sp1",
          child_id: id,
          persona: "research",
          label,
          depth: 1,
        };
      yield {
        type: "tool_result",
        tool_call_id: "sp1",
        ok: true,
        summary: "started",
        result_brief: "3 helpers started",
      };
      yield {
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: "k2",
        ok: true,
        stop_reason: "end_turn",
        summary: "No CVEs.",
        tree_spent: 100,
        tree_budget: 1000,
      };
      yield {
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: "k3",
        ok: false,
        stop_reason: "error",
        summary: "ERROR: boom",
        tree_spent: 120,
        tree_budget: 1000,
      };
      yield { type: "text_delta", text: "Working my own part." };
      await gate;
      yield {
        type: "tool_view",
        tool_call_id: "sp1",
        view: {
          view: "subagent_synthesis",
          surface: "inline",
          data: {
            ran: 3,
            failed: 1,
            truncated: false,
            children: [{ label: "Pricing", persona: "research", ok: true, summary: "cheap" }],
          },
          refs: [],
        },
      };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "compare" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(3));
    expect(container.querySelector(".fb-sa")).toBeNull();
    expect(screen.getByText("1 helper running")).toBeInTheDocument();
    // Where jerv started them, a marker inside the answer points down to the lanes.
    const marker = container.querySelector(".bubble .fb-hsm");
    expect(marker).not.toBeNull();
    expect(marker?.textContent).toContain("3 helpers working");
    expect(container.querySelector(".fb-hl")?.id).toBe("fb-hl-sp1");

    await act(async () => release());
    await waitFor(() => expect(container.querySelector(".tv-syn")).not.toBeNull());
    expect(container.querySelector(".fb-hl")).toBeNull();
    expect(container.querySelector(".fb-hsm")).toBeNull();
  });

  it("shows jerv's direction in a working helper's chat, and its Stop ends that helper alone", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "run-7" };
      yield { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: [] } };
      yield {
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: "k1",
        persona: "research",
        label: "100m world record",
        depth: 1,
      };
      yield {
        type: "tool_result",
        tool_call_id: "sp1",
        ok: true,
        summary: "started",
        result_brief: "1 helper started",
      };
      yield {
        type: "subagent_delta",
        tool_call_id: "sp1",
        child_id: "k1",
        channel: "reasoning",
        text: "Unclear brief; ask.",
      };
      yield {
        type: "subagent_tool",
        tool_call_id: "sp1",
        child_id: "k1",
        name: "ask_jerv",
        arg: "Indoor too?",
        ok: true,
      };
      yield {
        type: "subagent_note",
        tool_call_id: "sp1",
        child_id: "k1",
        kind: "message",
        text: "Outdoor only.",
        to: "",
      };
      await gate;
      yield { type: "done", stop_reason: "end_turn" };
    }
    const stopChatHelper = vi.fn(async () => {});
    const cancelChatRun = vi.fn(async () => {});
    const d = deps({
      chat: answer,
      stopChatHelper,
      cancelChatRun,
      listSessions: vi.fn(async () => [
        session(),
        session({ id: "k1", title: "100m world record", parent_session_id: "s1" }),
      ]),
    });
    render(<Harness d={d} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Its lane shows the newest word: what jerv told it.
    const lane = await screen.findByRole("button", { name: /100m world record.*Open its chat/ });
    expect(lane).toHaveTextContent("jerv says · Outdoor only.");
    // The parent's thinking stays in its capped box; the helper's runs full height.
    expect(screen.getByLabelText("Conversation")).not.toHaveClass("fb-helper-chat");
    fireEvent.click(lane);
    expect((await screen.findAllByText("Indoor too?")).length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Conversation")).toHaveClass("fb-helper-chat");
    // Its talk with jerv reads as messages in the chat, not lines inside the thinking.
    const asked = screen.getByText("asked jerv").closest(".fb-hs");
    expect(asked).toHaveClass("fb-hs-helper");
    expect(asked).toHaveTextContent("Indoor too?");
    const said = screen.getByText("jerv says").closest(".fb-hs");
    expect(said).toHaveClass("fb-hs-jerv");
    expect(said).toHaveTextContent("Outdoor only.");
    expect(screen.getAllByText("Outdoor only.").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Stop this helper" }));
    await waitFor(() => expect(stopChatHelper).toHaveBeenCalledWith("run-7", "k1"));
    // The parent's turn is not canceled.
    expect(cancelChatRun).not.toHaveBeenCalled();
    await act(async () => release());
  });

  it("marks a working helper's live thinking as the text its chat follows, and only while live", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "run-7" };
      yield { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: [] } };
      yield {
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: "k1",
        persona: "research",
        label: "100m world record",
        depth: 1,
      };
      yield {
        type: "tool_result",
        tool_call_id: "sp1",
        ok: true,
        summary: "started",
        result_brief: "1 helper started",
      };
      yield {
        type: "subagent_delta",
        tool_call_id: "sp1",
        child_id: "k1",
        channel: "reasoning",
        text: "Checking the compose file.",
      };
      await gate;
      yield {
        type: "subagent_tool",
        tool_call_id: "sp1",
        child_id: "k1",
        name: "web_fetch",
        arg: "example.org",
        ok: true,
      };
      yield { type: "done", stop_reason: "end_turn" };
    }
    // jsdom lays nothing out; give the trace a height so the chat's runway has one to ease.
    const realRect = HTMLElement.prototype.getBoundingClientRect;
    const rect = vi
      .spyOn(HTMLElement.prototype, "getBoundingClientRect")
      .mockImplementation(function (this: HTMLElement) {
        return this.classList.contains("fb-hw-trace")
          ? DOMRect.fromRect({ width: 300, height: 40 })
          : realRect.call(this);
      });
    const d = deps({
      chat: answer,
      listSessions: vi.fn(async () => [
        session(),
        session({ id: "k1", title: "100m world record", parent_session_id: "s1" }),
      ]),
    });
    render(<Harness d={d} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    fireEvent.click(
      await screen.findByRole("button", { name: /100m world record.*Open its chat/ }),
    );
    const trace = await screen.findByText("Checking the compose file.", {
      selector: ".fb-hw-trace",
    });
    expect(trace).toHaveAttribute("data-trace-live");
    // The chat eases it: its runway is on it, as on a live answer.
    try {
      await waitFor(() => expect(trace).toHaveAttribute("data-live-runway"));
    } finally {
      rect.mockRestore();
    }
    expect(screen.getByRole("button", { name: "Stop this helper" })).toBeInTheDocument();
    await act(async () => release());
    await waitFor(() =>
      expect(
        screen.queryByText("Checking the compose file.", { selector: ".fb-hw-trace" }) ?? trace,
      ).not.toHaveAttribute("data-trace-live"),
    );
  });

  it("opens a helper's own chat from its lane, live, and back returns to the parent", async () => {
    // A lane opens that helper's whole chat (owner 2026-12-19). It is still working, so
    // nothing is stored: its chat is drawn from the parent's live fan, and back climbs home.
    let release = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: [] } };
      yield {
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: "k1",
        persona: "research",
        label: "100m world record",
        depth: 1,
      };
      yield {
        type: "tool_result",
        tool_call_id: "sp1",
        ok: true,
        summary: "started",
        result_brief: "1 helper started",
      };
      yield {
        type: "subagent_delta",
        tool_call_id: "sp1",
        child_id: "k1",
        channel: "reasoning",
        text: "Verify with World Athletics.",
      };
      yield {
        type: "subagent_tool",
        tool_call_id: "sp1",
        child_id: "k1",
        name: "web_search",
        arg: "World Athletics 100 m record",
        ok: true,
      };
      yield { type: "text_delta", text: "Working my own part." };
      await settle;
      yield {
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: "k1",
        ok: true,
        stop_reason: "end_turn",
        summary: "Bolt, 9.58.",
        tree_spent: 10,
        tree_budget: 100,
      };
      await gate;
      yield { type: "done", stop_reason: "end_turn" };
    }
    let finish = () => {};
    const settle = new Promise<void>((r) => {
      finish = r;
    });
    // The helper's turn is stored only once it settles (backend `_persist_child`), and is
    // written just after it reports done: the first reads after settling still find nothing.
    let k1Reads = 0;
    const getTranscript = vi.fn(async (id: string): Promise<TranscriptTurn[]> => {
      if (id !== "k1") return [];
      k1Reads += 1;
      return k1Reads < 3
        ? []
        : [{ role: "assistant", content: "Stored: Bolt, 9.58, Berlin 2009.", tools: [] }];
    });
    const d = deps({
      chat: answer,
      getTranscript,
      listSessions: vi.fn(async () => [
        session(),
        session({ id: "k1", title: "100m world record", parent_session_id: "s1" }),
      ]),
    });
    const { container } = render(<Harness d={d} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    const lane = await screen.findByRole("button", { name: /100m world record.*Open its chat/ });
    fireEvent.click(lane);
    await waitFor(() => expect(container.querySelector(".fb-hl")).toBeNull());
    expect(await screen.findByText(/Verify with World Athletics/)).toBeInTheDocument();
    expect(screen.queryByText("Working my own part.")).not.toBeInTheDocument();
    // Its loop owns the session while it works: nothing to send into.
    expect(screen.queryByText(/Stored:/)).not.toBeInTheDocument();

    // Once it settles its summary holds until the stored turn is readable, then that shows.
    await act(async () => finish());
    expect(await screen.findByText("Bolt, 9.58.")).toBeInTheDocument();
    expect(
      await screen.findByText(/Stored: Bolt, 9\.58, Berlin 2009\./, undefined, { timeout: 4000 }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "back" }));
    expect(await screen.findByText("Working my own part.")).toBeInTheDocument();
    expect(container.querySelector(".fb-hl")).not.toBeNull();
    await act(async () => release());
  });

  it("keeps a Coder task call's subagents in the chat once the turn ends", async () => {
    // A Coder child is an OpenCode session in the sandbox: no roster card or session of its
    // own takes over, so its fan must stay where the owner can read what it did.
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "t1", name: "coder.think", arguments: { title: "task" } };
      yield {
        type: "subagent_spawned",
        tool_call_id: "t1",
        child_id: "ses_c",
        persona: "explore",
        label: "Find the slot map",
        depth: 1,
      };
      yield {
        type: "subagent_done",
        tool_call_id: "t1",
        child_id: "ses_c",
        ok: true,
        stop_reason: "done",
        summary: "In slot_map.py.",
        tree_spent: 0,
        tree_budget: 0,
      };
      yield { type: "tool_result", tool_call_id: "t1", ok: true, summary: "found" };
      yield { type: "text_delta", text: "Found it." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "where" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByText("Found it.")).toBeInTheDocument());
    expect(container.querySelector(".fb-sa")).not.toBeNull();
    expect(screen.getByText("Find the slot map")).toBeInTheDocument();
    // Nothing to open: the child is not a jerv session.
    expect(screen.queryByText(/Open sub-agent session/)).toBeNull();
  });

  it("shows the live fan mid-stream even with no answer or reasoning yet (non-reasoning model)", async () => {
    // A non-reasoning model streams neither prose nor a thinking trace during the spawn,
    // so the only thing the turn has to show is the fan. The bubble must not be held back
    // (the streaming-hold guard) or the research roster is invisible for the whole run.
    let resolve: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resolve = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: [] } };
      yield {
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: "k1",
        persona: "research",
        label: "Troutdale News",
        depth: 1,
      };
      await gate; // hold the turn open mid-fan — no text_delta, no reasoning_delta, no done
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "compare them" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The fan renders while still streaming, before any answer text exists.
    await waitFor(() => expect(container.querySelector(".fb-sa")).not.toBeNull());
    expect(screen.getByText("Troutdale News")).toBeInTheDocument();
    act(() => resolve());
  });

  it("drives deep_produce through the deep-research timeline with the fan nested", async () => {
    // deep_produce is the same engine/pipeline as deep_research (DEEP_PRODUCE_PLAN.md), so a
    // live deep_produce turn must render the DeepResearchProgress checklist and NEST its fan
    // inside the active stage — never the generic LiveToolStatus + a standalone fan block.
    let resolve: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resolve = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "dp1", name: "deep_produce", arguments: { question: "q" } };
      yield { type: "tool_progress", tool_call_id: "dp1", step: 2, total: 0, label: "Researching" };
      yield {
        type: "subagent_spawned",
        tool_call_id: "dp1",
        child_id: "k1",
        persona: "research",
        label: "Homemade Biscuits",
        depth: 1,
      };
      await gate; // hold the turn open mid-run so the live surface is what renders
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make a plan" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The deep-research pipeline checklist renders (the timeline), not a bare status line.
    await waitFor(() => expect(container.querySelector(".fb-drp-step")).not.toBeNull());
    expect(screen.getByText("Plan")).toBeInTheDocument();
    // The fan is nested inside the timeline — no standalone fan block below the answer.
    expect(screen.getByText("Homemade Biscuits")).toBeInTheDocument();
    expect(container.querySelector(".fb-drp .fb-sa, .fb-drp-step .fb-sa")).not.toBeNull();
    act(() => resolve());
  });

  it("follows the stream only while the reader is pinned to the bottom", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "reply" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));

    // jsdom has no layout engine; stand in the metrics the stick math reads so
    // distance-from-bottom is computable (scrollHeight − scrollTop − clientHeight).
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });

    function send(text: string): void {
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: text } });
      fireEvent.click(screen.getByRole("button", { name: "send" }));
    }

    // Pinned to the foot by default: the first turn takes the view to the bottom (its foot:
    // scrollHeight − clientHeight, which jsdom does not clamp to on its own).
    send("one");
    await waitFor(() => expect(chat.scrollTop).toBe(700));

    // The reader scrolls up to read back — following stops, so the next turn
    // leaves their position untouched.
    readerScroll(chat, 120);
    chat.appendChild(document.createElement("pre"));
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    expect(chat.scrollTop).toBe(120);

    // Returning to the foot re-arms the follow.
    readerScroll(chat, 700);
    send("two");
    await waitFor(() => expect(chat.scrollTop).toBe(700));
  });

  it("brings the chat down to a new question the owner asks, even scrolled up", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "reply" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });
    const send = (text: string) => {
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: text } });
      fireEvent.click(screen.getByRole("button", { name: "send" }));
    };
    send("one");
    await waitFor(() => expect(screen.getAllByText("reply")).toHaveLength(1));
    await waitFor(() => expect(chat.scrollTop).toBe(700));
    readerScroll(chat, 120);
    send("two");
    await waitFor(() => expect(screen.getByText("two")).toBeInTheDocument());
    await waitFor(() => expect(chat.scrollTop).toBe(700));
  });

  it("brings the chat down to a message the owner sends mid-turn, even scrolled up", async () => {
    let release: () => void = () => {};
    const gate = () =>
      new Promise<void>((r) => {
        release = r;
      });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "reasoning_delta", text: "working it out" };
      await gate();
      yield { type: "reasoning_delta", text: " and more" };
      await gate();
      yield { type: "done", stop_reason: "end_turn" };
    }
    const sendOwnerNote = vi.fn(async () => ({ id: "n1", sentAt: 1000 }));
    render(<Harness d={deps({ chat: answer, sendOwnerNote })} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find logos" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(chat.scrollTop).toBe(700));

    // A little short of the foot is enough to have let go of the follow.
    readerScroll(chat, 640);
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "use a white logo" } });
    fireEvent.click(screen.getByRole("button", { name: "send now" }));
    await waitFor(() => expect(screen.getByText("use a white logo")).toBeInTheDocument());
    await waitFor(() => expect(chat.scrollTop).toBe(700));

    // Only a new message pins: scrolled up again, the turn going on with the same message
    // still waiting leaves the view be.
    readerScroll(chat, 120);
    act(() => release());
    await waitFor(() => expect(chat.textContent).toContain("and more"));
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    expect(chat.scrollTop).toBe(120);
    act(() => release());
  });

  it("re-pins the foot when the viewport resizes out of band (status line)", async () => {
    // The status line below the chat appears/hides on its own timers, shrinking or
    // growing the scroll box with no `messages` change. A ResizeObserver must catch
    // that and keep the newest turn in view — otherwise the last bubble slips behind
    // the status line. Stand in jsdom's missing layout metrics, then fire the resize.
    render(<Harness d={deps()} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });

    const observers = (globalThis.ResizeObserver as unknown as { instances: { trigger(): void }[] })
      .instances;
    expect(observers.length).toBeGreaterThan(0);
    const ro = observers[observers.length - 1];

    // Pinned (default): an out-of-band resize re-snaps to the foot.
    chat.scrollTop = 0;
    ro?.trigger();
    await waitFor(() => expect(chat.scrollTop).toBe(700));

    // Scrolled up to read back: a resize must not yank the view down.
    readerScroll(chat, 120);
    ro?.trigger();
    expect(chat.scrollTop).toBe(120);
  });

  it("re-pins when a turn grows without a mutation (a trace opening, an image laying out)", async () => {
    // A Thought or Worked body opens by transitioning its height and an image lays out
    // late: the turn's own box resizes with no DOM change after the first frame. Each
    // turn, including one appended later, must be watched for size.
    render(<Harness d={deps()} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });
    const observers = (
      globalThis.ResizeObserver as unknown as {
        instances: { observed: Element[]; trigger(): void }[];
      }
    ).instances;
    const ro = observers.find((o) => o.observed.includes(chat));
    expect(ro).toBeDefined();

    const turn = document.createElement("div");
    chat.appendChild(turn);
    await waitFor(() => expect(ro?.observed).toContain(turn));

    chat.scrollTop = 0;
    ro?.trigger();
    await waitFor(() => expect(chat.scrollTop).toBe(700));

    turn.remove();
    await waitFor(() => expect(ro?.observed).not.toContain(turn));
  });

  it("follows content that grows with no new message (paced reveal, a late code block)", async () => {
    // The reveal keeps typing out text the stream already delivered, so the DOM grows
    // while `messages` stands still. Pinned, that growth must re-snap; scrolled up, not.
    render(<Harness d={deps()} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });

    chat.scrollTop = 0;
    chat.appendChild(document.createElement("pre"));
    await waitFor(() => expect(chat.scrollTop).toBe(700));

    // A slow drag up lets go even inside the foot's slack.
    readerScroll(chat, 700);
    readerScroll(chat, 690);
    chat.appendChild(document.createElement("pre"));
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    expect(chat.scrollTop).toBe(690);
  });

  it("keeps following when the content, not the reader, moves the view", async () => {
    render(<Harness d={deps()} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    let height = 1000;
    Object.defineProperty(chat, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });
    chat.scrollTop = 700;
    fireEvent.scroll(chat);

    // A trace folds: the box clamps scrollTop down, onto the foot exactly.
    height = 800;
    chat.scrollTop = 500;
    fireEvent.scroll(chat);
    // Content grows past the slack before the snap's scroll event lands.
    height = 1200;
    fireEvent.scroll(chat);
    chat.appendChild(document.createElement("pre"));
    await waitFor(() => expect(chat.scrollTop).toBe(900));
  });

  it("lets go for a key scroll with the focus on the page, and a touch ended off the chat", async () => {
    render(<Harness d={deps()} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    Object.defineProperty(chat, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });
    chat.scrollTop = 700;
    fireEvent.scroll(chat);
    fireEvent.keyDown(document.body, { key: "PageUp" });
    chat.scrollTop = 400;
    fireEvent.scroll(chat);
    chat.appendChild(document.createElement("pre"));
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    expect(chat.scrollTop).toBe(400);

    // A finger on streaming text that was replaced ends its touch on a detached node: the
    // window still sees it, so the hold does not outlive the finger.
    readerScroll(chat, 700);
    const word = document.createElement("span");
    chat.appendChild(word);
    fireEvent.touchStart(word);
    word.remove();
    fireEvent.touchEnd(window);
    await new Promise((r) => setTimeout(r, 450));
    chat.scrollTop = 500;
    fireEvent.scroll(chat);
    chat.appendChild(document.createElement("pre"));
    await waitFor(() => expect(chat.scrollTop).toBe(700));
  });

  it("keeps following when a clamp and a new turn land in one scroll event", async () => {
    // The composer empties as a question is sent, so the box clamps its scroll up, and the
    // answer's first row lands before that scroll's event: one event that moved up and is
    // far from the foot, with nobody touching the chat (owner, 2026-12-25).
    render(<Harness d={deps()} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    let height = 1000;
    Object.defineProperty(chat, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(chat, "clientHeight", { value: 300, configurable: true });
    chat.scrollTop = 700;
    fireEvent.scroll(chat);

    chat.scrollTop = 660;
    height = 1300;
    fireEvent.scroll(chat);
    chat.appendChild(document.createElement("pre"));
    await waitFor(() => expect(chat.scrollTop).toBe(1000));

    // A finger lifting off Send, not the chat, leaves the clamp still nobody's.
    fireEvent.touchEnd(document.body);
    chat.scrollTop = 960;
    height = 1400;
    fireEvent.scroll(chat);
    chat.appendChild(document.createElement("pre"));
    await waitFor(() => expect(chat.scrollTop).toBe(1100));

    // The same move with the reader's finger on the chat is theirs, and lets go.
    readerScroll(chat, 600);
    chat.appendChild(document.createElement("pre"));
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    expect(chat.scrollTop).toBe(600);
  });

  it("drops the live answer's runway once the model moves on to tools or reasoning", async () => {
    let next: () => void = () => {};
    const step = () =>
      new Promise<void>((r) => {
        next = r;
      });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "I'll find the launch details." };
      await step();
      yield { type: "tool_call", id: "a1", name: "web_search", arguments: { query: "x" } };
      yield { type: "tool_result", tool_call_id: "a1", ok: true, summary: "found" };
      await step();
      yield { type: "reasoning_delta", text: "hmm thinking more" };
      await step();
      yield { type: "text_delta", text: " Found it." };
      await new Promise(() => {});
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    const live = () => container.querySelector(".bubble.ai .md[data-stream-live]");

    // Writing: the answer keeps its line of runway.
    await screen.findByText(/find the launch details/);
    expect(live()).not.toBeNull();
    // A call made after its last words: the model has moved on, so no reserved line.
    act(() => next());
    await screen.findByRole("button", { name: /Worked/ });
    await waitFor(() => expect(live()).toBeNull());
    // Reasoning after the answer: still not writing it.
    act(() => next());
    await screen.findByText(/hmm thinking more/);
    expect(live()).toBeNull();
    // Words again: the runway comes back for them.
    act(() => next());
    await screen.findByText(/Found it/);
    await waitFor(() => expect(live()).not.toBeNull());
  });

  it("splits an image turn into preamble, image, and reply bubbles", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "I'll make that now." };
      yield { type: "tool_call", id: "g1", name: "generate_image", arguments: { prompt: "a fox" } };
      yield { type: "tool_result", tool_call_id: "g1", ok: true, summary: "generated" };
      yield {
        type: "tool_view",
        tool_call_id: "g1",
        view: {
          view: "generated_image",
          surface: "inline",
          data: { image_id: "img_1", kind: "generate", prompt: "a fox", width: 768, height: 768 },
          refs: [],
        },
      };
      yield { type: "text_delta", text: "Here's the fox." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make a fox" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(screen.getByText("Here's the fox.")).toBeInTheDocument());
    // The preamble and the reply are separate assistant bubbles…
    expect(screen.getByText("I'll make that now.")).toBeInTheDocument();
    expect(container.querySelectorAll(".bubble.ai")).toHaveLength(3);
    // …with the image standing alone in its own media bubble.
    const media = container.querySelector(".bubble.ai.bubble-media");
    expect(media?.querySelector(".tv-genimg")).not.toBeNull();
    // The Worked disclosure rides the reply bubble (the turn still ran one tool).
    expect(screen.getByRole("button", { name: /Worked/ })).toHaveTextContent("1 step");
  });

  it("leads the bubble after a closing picture with the foot, so no rule sits over nothing", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "Painting it now." };
      yield { type: "tool_call", id: "g1", name: "generate_image", arguments: { prompt: "a fox" } };
      yield { type: "tool_result", tool_call_id: "g1", ok: true, summary: "generated" };
      yield {
        type: "tool_view",
        tool_call_id: "g1",
        view: {
          view: "generated_image",
          surface: "inline",
          data: { image_id: "img_1", kind: "generate", prompt: "a fox", width: 768, height: 768 },
          refs: [],
        },
      };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make a fox" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await screen.findByRole("button", { name: /Worked/ });

    // The foot's bubble holds nothing above it: the strip is its first child, the shape the
    // stylesheet keys on to drop the separator rule and its top margin.
    const bubbles = [...container.querySelectorAll(".bubble.ai")];
    expect(bubbles.at(-2)?.classList.contains("bubble-media")).toBe(true);
    expect(bubbles.at(-1)?.firstElementChild?.classList.contains("fb-act-foot")).toBe(true);
  });

  it("tracks a music render from the call until its card lands", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield {
        type: "tool_call",
        id: "m1",
        name: "generate_music",
        arguments: { prompt: "ambient", seconds: 60, title: "Dock Lights" },
      };
      await gate;
      yield { type: "tool_result", tool_call_id: "m1", ok: true, summary: "composed" };
      yield { type: "text_delta", text: "Here it is." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "a song" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // No step has arrived yet (the model loads and plans first), and the tracker is up.
    await waitFor(() => expect(screen.getByText("Getting ready to compose")).toBeInTheDocument());
    expect(screen.getByText("Dock Lights")).toBeInTheDocument();
    release();
    await waitFor(() => expect(screen.getByText("Here it is.")).toBeInTheDocument());
    expect(screen.queryByText("Getting ready to compose")).toBeNull();
  });

  it("drops the music tracker once a turn ends with the render unsettled", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "m1", name: "generate_music", arguments: { prompt: "a" } };
      yield {
        type: "tool_progress",
        tool_call_id: "m1",
        step: 3,
        total: 8,
        label: "Composing 60 s of music, step 3 of 8",
      };
      yield { type: "text_delta", text: "Cut short." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "a song" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByText("Cut short.")).toBeInTheDocument());
    await waitFor(() => expect(screen.queryByText(/Composing/)).toBeNull());
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("sets each card where its call ran, so images and cards follow the prose in order", async () => {
    const image = (id: string): ChatEvent => ({
      type: "tool_view",
      tool_call_id: id,
      view: {
        view: "generated_image",
        surface: "inline",
        data: { image_id: `img_${id}`, kind: "generate", prompt: "a", width: 64, height: 64 },
        refs: [],
      },
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "First shots.\n\n" };
      yield { type: "tool_call", id: "g1", name: "generate_image", arguments: { prompt: "a" } };
      yield { type: "tool_result", tool_call_id: "g1", ok: true, summary: "generated" };
      yield image("g1");
      yield { type: "text_delta", text: "Now the plan.\n\n" };
      yield { type: "tool_call", id: "p1", name: "write_plan", arguments: {} };
      yield { type: "tool_result", tool_call_id: "p1", ok: true, summary: "planned" };
      yield {
        type: "tool_view",
        tool_call_id: "p1",
        view: {
          view: "plan_card",
          surface: "inline",
          data: {
            plan_id: "p1",
            session_id: "s1",
            body: "# Trip\n- [ ] book",
            status: "not_approved",
          },
          refs: [],
        },
      };
      yield { type: "text_delta", text: "Last shot.\n\n" };
      yield { type: "tool_call", id: "g2", name: "generate_image", arguments: { prompt: "b" } };
      yield { type: "tool_result", tool_call_id: "g2", ok: true, summary: "generated" };
      yield image("g2");
      yield { type: "text_delta", text: "All done." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    vi.spyOn(api, "getPlan").mockRejectedValue(new Error("offline"));
    const { container } = render(
      <Harness
        d={deps({
          chat: answer,
          listSessions: vi.fn(async () => [session({ plan_status: "not_approved" })]),
        })}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByText("All done.")).toBeInTheDocument());

    // Prose, picture, prose, picture, closing prose, in the order it ran; the plan stays out.
    const bubbles = [...container.querySelectorAll(".bubble.ai")];
    const shape = bubbles.map((b) => {
      if (b.classList.contains("bubble-media")) return "img";
      const parts: string[] = [];
      for (const n of b.querySelectorAll(".plan-card, .md > p, p")) {
        if (n.closest(".plan-card") && !n.classList.contains("plan-card")) continue;
        if (n.closest(".fb-activity, .tool-view") && !n.classList.contains("plan-card")) continue;
        parts.push(n.classList.contains("plan-card") ? "[plan]" : (n.textContent ?? ""));
      }
      return [...new Set(parts)].join(" | ");
    });
    expect(shape).toEqual([
      "First shots.",
      "img",
      "Now the plan. | Last shot.",
      "img",
      expect.stringMatching(/^All done\./),
    ]);
    expect(bubbles[1]?.querySelector("[data-image-id='img_g1'], img")).not.toBeNull();
  });

  it("says what the render waits on before its first step", async () => {
    let release: () => void = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield {
        type: "tool_call",
        id: "g1",
        name: "generate_image",
        arguments: { prompt: "a duck" },
      };
      yield {
        type: "tool_progress",
        tool_call_id: "g1",
        step: 0,
        total: 0,
        label: "Queued behind ACE-Step 1.5, 1 ahead",
      };
      await held;
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "a duck" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await screen.findByText("Queued behind ACE-Step 1.5, 1 ahead");
    release();
  });

  it("runs one steady bar from the sampler's steps into the finish", async () => {
    // The sampler's steps fill the bar's first stretch; once the last one lands the card
    // says "finishing…" and keeps creeping on, never restarting at "step 1".
    let release: () => void = () => {};
    const atLastStep = new Promise<void>((r) => {
      release = r;
    });
    let next: () => void = () => {};
    const midway = new Promise<void>((r) => {
      next = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "g1", name: "edit_image", arguments: { prompt: "a duck" } };
      yield {
        type: "tool_progress",
        tool_call_id: "g1",
        step: 2,
        total: 4,
        preview: "data:image/jpeg;base64,AAA",
      };
      await midway;
      yield {
        type: "tool_progress",
        tool_call_id: "g1",
        step: 4,
        total: 4,
        preview: "data:image/jpeg;base64,BBB",
      };
      await atLastStep;
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "add a duck" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await screen.findByText("step 2 of 4");
    expect(screen.getByText("43%")).toBeInTheDocument();
    next();
    await screen.findByText("finishing…");
    const pct = Number.parseInt(document.querySelector(".fb-genprev-pct")?.textContent ?? "", 10);
    expect(pct).toBeGreaterThanOrEqual(85);
    release();
  });

  it("shows a counted phase's done and total beside a bar that takes the row", async () => {
    // A long counted phase: the owner reads how far along it is, not only a sliver.
    let release: () => void = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "v1", name: "analyze_video", arguments: {} };
      yield { type: "tool_progress", tool_call_id: "v1", step: 312, total: 1200, label: "frames" };
      await held;
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await screen.findByText("312 / 1,200");
    const status = document.querySelector(".fb-toolstatus");
    expect(status?.classList.contains("is-counted")).toBe(true);
    const fill = status?.querySelector<HTMLElement>(".fb-toolstatus-fill");
    expect(fill?.style.width).toBe("26%");
    release();
  });

  it("leaves the count off when the phase's label already carries it", async () => {
    let release: () => void = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "a1", name: "analyze_video", arguments: {} };
      yield {
        type: "tool_progress",
        tool_call_id: "a1",
        step: 12,
        total: 30,
        label: "Analyzing frame 12/30",
      };
      await held;
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "look" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await screen.findByText("Analyzing frame 12/30");
    expect(document.querySelector(".fb-toolstatus-count")).toBeNull();
    release();
  });

  it("maps sampler steps and the finish onto one rising bar and a falling blur", () => {
    const start = renderProgress(0, 4, 0);
    const mid = renderProgress(2, 4, 0);
    const last = renderProgress(4, 4, 0);
    const later = renderProgress(4, 4, 5000);
    const much = renderProgress(4, 4, 600_000);
    expect([start.pct, mid.pct, last.pct]).toEqual([0, 42.5, 85]);
    expect(later.pct).toBeGreaterThan(last.pct);
    // The creep never claims done: only the final image ends the card.
    expect(much.pct).toBeLessThanOrEqual(99);
    expect(start.blur).toBeGreaterThan(mid.blur);
    // The latent preview never goes crisp: it bottoms out at the floor the final view's
    // placeholder holds, so the hand-off doesn't jump.
    expect(last.blur).toBe(later.blur);
    expect(last.blur).toBeGreaterThan(0);
    // No step count yet is the "preparing" state.
    expect(renderProgress(0, 0, 0).pct).toBe(0);
  });

  it("tucks the Thinking/Worked foot inside the analysis card as one unified component", async () => {
    // A video_analysis (or task_status) card is self-framed and full-bleed, so like an image
    // it gets its own frameless media bubble — and the turn's thinking + tool-use disclosure
    // is tucked INSIDE that card's frame (`.fb-analysis-card` wraps card + foot) so the whole
    // analysis reads as ONE component, not a card with a separate box floating beneath it.
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "let me analyze the stream" };
      yield { type: "tool_call", id: "v1", name: "analyze_stream", arguments: { url: "y" } };
      yield { type: "tool_result", tool_call_id: "v1", ok: true, summary: "analyzed" };
      yield {
        type: "tool_view",
        tool_call_id: "v1",
        view: {
          view: "video_analysis",
          surface: "inline",
          data: {
            source: "stream",
            youtube_id: "abc",
            filename: "SpaceX",
            summary: "a summary",
            frames: [],
          },
          refs: [],
        },
      };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "analyze" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await screen.findByRole("button", { name: /Worked/ });

    // The card rides its own frameless media bubble, and the "Thinking / Worked" foot is
    // tucked inside the SAME card frame (the `.fb-analysis-card` wrapper) — one unified unit.
    const media = container.querySelector(".bubble.ai.bubble-media");
    expect(media?.querySelector(".tv-vid")).not.toBeNull();
    const unified = media?.querySelector(".fb-analysis-card");
    expect(unified?.querySelector(".tv-vid")).not.toBeNull();
    expect(unified?.querySelector(".fb-act-foot")).not.toBeNull();
    // The foot lives inside the media bubble now (not a separate one below it).
    const foot = container.querySelector(".fb-act-foot");
    expect(foot?.closest(".bubble.ai.bubble-media")).not.toBeNull();
    expect(screen.getByRole("button", { name: /Worked/ })).toHaveTextContent("1 step");
    expect(screen.getByRole("button", { name: /Thought/ })).toBeInTheDocument();
  });

  it("draws no empty reply bubble under a background job's card", async () => {
    // A deferred turn ends on its task_status card with no prose. A check on the staged
    // proposals that was always true drew an empty bubble beneath every analysis card.
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "v1", name: "analyze_stream", arguments: { url: "y" } };
      yield { type: "tool_result", tool_call_id: "v1", ok: true, summary: "Analyzing" };
      yield {
        type: "tool_view",
        tool_call_id: "v1",
        view: {
          view: "task_status",
          surface: "inline",
          data: { result_id: "r1", result_view: "video_analysis", title: "Analyzing video" },
          refs: [],
        },
      };
      yield { type: "done", stop_reason: "deferred" };
    }
    const { container } = render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "listen" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await screen.findByRole("button", { name: /Worked/ });
    const replies = [...container.querySelectorAll(".bubble.ai")];
    expect(replies).toHaveLength(1);
    expect(replies[0]?.classList.contains("bubble-media")).toBe(true);
  });

  it("holds a finished job's follow-up until the chat is free, rather than dropping it", async () => {
    const waits: number[] = [];
    const busy = [true, true, false];
    const send = vi.fn(async () => true);
    const ok = await sendWhenFree(
      send,
      () => busy.shift() ?? false,
      async (ms) => {
        waits.push(ms);
      },
    );
    expect(ok).toBe(true);
    // Sent once, after the owner's turn ended: never probed while busy.
    expect(send).toHaveBeenCalledTimes(1);
    expect(waits).toHaveLength(2);
  });

  it("carries a prior image's id+seed into the next turn's history", async () => {
    const seen: ChatRequest[] = [];
    async function* chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
      seen.push(body);
      if (seen.length === 1) {
        yield { type: "text_delta", text: "made it" };
        yield { type: "tool_call", id: "g1", name: "generate_image", arguments: {} };
        yield { type: "tool_result", tool_call_id: "g1", ok: true, summary: "ok" };
        yield {
          type: "tool_view",
          tool_call_id: "g1",
          view: {
            view: "generated_image",
            surface: "inline",
            refs: [],
            data: {
              image_id: "img_42",
              kind: "generate",
              prompt: "a fox",
              width: 768,
              height: 768,
              seed: 99,
            },
          },
        };
        yield { type: "done", stop_reason: "end_turn" };
      } else {
        yield { type: "text_delta", text: "ok" };
        yield { type: "done", stop_reason: "end_turn" };
      }
    }
    render(<Harness d={deps({ chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make a fox" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByText("made it")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make it night" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(seen).toHaveLength(2));

    // The follow-up turn's history names the prior image so the model can edit it or
    // reuse its seed — the picture it can't otherwise see across turns.
    const second = seen[1];
    const assistant = second?.history?.find((h) => h.role === "assistant");
    expect(assistant?.content).toContain("source_image_id=img_42");
    expect(assistant?.content).toContain("seed=99");
  });

  it("carries a prior attachment's id into the next turn's history", async () => {
    // A replayed user turn with an image attachment: its id must reach the follow-up
    // turn's history so the model can analyze_image / edit_image it instead of guessing.
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        {
          role: "user",
          content: "what is in this image?",
          tools: [],
          attachments: [
            { id: "att_7", filename: "fish.png", media_type: "image/png", size_bytes: 10 },
          ],
        },
        { role: "assistant", content: "A person on a beach.", tools: [] },
      ],
    );
    const seen: ChatRequest[] = [];
    async function* chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
      seen.push(body);
      yield { type: "text_delta", text: "ok" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ getTranscript, chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    await waitFor(() => expect(screen.getByText("what is in this image?")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("Composer"), {
      target: { value: "is the person female?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(seen).toHaveLength(1));

    const user = seen[0]?.history?.find((h) => h.role === "user");
    expect(user?.content).toContain("source_attachment_id=att_7");
    expect(user?.content).toContain("fish.png");
  });

  it("shows a web tool's url inline on its step row, truncating not wrapping", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "read it" };
      yield {
        type: "tool_call",
        id: "c1",
        name: "web_fetch",
        arguments: { url: "https://example.com/a/very/long/path" },
      };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "page text" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "fetch it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    fireEvent.click(await screen.findByRole("button", { name: /Worked/ }));
    const arg = document.querySelector(".fb-step-arg");
    expect(arg?.textContent).toBe("https://example.com/a/very/long/path");
    // The whole url stays reachable on hover even when the row clips it.
    expect(arg).toHaveAttribute("title", "https://example.com/a/very/long/path");
  });

  it("shows a Gmail search's query inline on its step row, like the web tools", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "checking" };
      yield {
        type: "tool_call",
        id: "c1",
        name: "gmail_search",
        arguments: { query: "from:wellsfargo card reissue", limit: 20 },
      };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "3 messages" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "search gmail" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    fireEvent.click(await screen.findByRole("button", { name: /Worked/ }));
    // The friendly label stands in for the raw tool name, and the searched query
    // rides the row inline (kept whole under the hover title even if clipped).
    expect(
      within(document.querySelector(".fb-steps") as HTMLElement).getByText("Searched Gmail"),
    ).toBeInTheDocument();
    const arg = document.querySelector(".fb-step-arg");
    expect(arg?.textContent).toBe("from:wellsfargo card reissue");
    expect(arg).toHaveAttribute("title", "from:wellsfargo card reissue");
  });

  it("streams reasoning into a Thinking disclosure, then collapses to a duration", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "let me think about this" };
      yield { type: "text_delta", text: "the answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "why?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The disclosure carries the trace; once the answer lands it settles to
    // "Thought …" and collapses (the trace stays a tap away).
    const thinking = await screen.findByRole("button", { name: /Thought/ });
    await waitFor(() => expect(screen.getByText("the answer")).toBeInTheDocument());
    expect(thinking).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(thinking);
    expect(thinking).toHaveAttribute("aria-expanded", "true");
    expect(document.querySelector(".fb-thinking-trace")?.textContent).toBe(
      "let me think about this",
    );
  });

  it("settles the Thought label to the whole turn's time, not just the reasoning", async () => {
    // Owner request 2026-10-06: the turn's total wall time on every settled reply. The clock
    // runs 112s between the send and the settle; the reasoning took a sliver of that.
    let clock = 5_000_000;
    const now = vi.spyOn(Date, "now").mockImplementation(() => clock);
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "hmm" };
      yield { type: "text_delta", text: "the answer" };
      await gate;
      clock += 112_000;
      yield { type: "done", stop_reason: "end_turn" };
    }
    try {
      render(<Harness d={deps({ chat: answer })} />);
      await waitFor(() => screen.getByLabelText("Conversation"));
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "why?" } });
      fireEvent.click(screen.getByRole("button", { name: "send" }));
      // Live: no total yet — the label is the reasoning phase's own ("Thought for 1s" floor).
      await waitFor(() => expect(screen.getByText("the answer")).toBeInTheDocument());
      expect(screen.queryByText(/Thought for 1m 52s/)).toBeNull();
      await act(async () => release());
      expect(await screen.findByRole("button", { name: /Thought for 1m 52s/ })).toBeVisible();
    } finally {
      now.mockRestore();
    }
  });

  it("shows a plain-text total on a settled turn that did no reasoning", async () => {
    let clock = 7_000_000;
    const now = vi.spyOn(Date, "now").mockImplementation(() => clock);
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "plain answer" };
      await gate;
      clock += 4_000;
      yield { type: "done", stop_reason: "end_turn" };
    }
    try {
      const { container } = render(<Harness d={deps({ chat: answer })} />);
      await waitFor(() => screen.getByLabelText("Conversation"));
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "hi" } });
      fireEvent.click(screen.getByRole("button", { name: "send" }));
      await waitFor(() => expect(screen.getByText("plain answer")).toBeInTheDocument());
      // Hidden while it streams.
      expect(container.querySelector(".fb-act-turn")).toBeNull();
      await act(async () => release());
      await waitFor(() =>
        expect(container.querySelector(".fb-act-turn")?.textContent).toBe("Thought for 4s"),
      );
      // Text, not a control: nothing behind it to open.
      expect(screen.queryByRole("button", { name: /Thought/ })).toBeNull();
    } finally {
      now.mockRestore();
    }
  });

  it("replays a reopened turn's total from the transcript's elapsed_ms", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "q1", tools: [] },
        { role: "assistant", content: "a1", tools: [], reasoning: "r", elapsed_ms: 112_000 },
        { role: "user", content: "q2", tools: [] },
        { role: "assistant", content: "a2", tools: [], elapsed_ms: 3_600_000 + 180_000 },
        { role: "user", content: "q3", tools: [] },
        { role: "assistant", content: "a3", tools: [], reasoning: "r", elapsed_ms: null },
      ],
    );
    const { container } = render(<Harness d={deps({ getTranscript })} />);
    expect(await screen.findByRole("button", { name: /Thought for 1m 52s/ })).toBeVisible();
    expect(container.querySelector(".fb-act-turn")?.textContent).toBe("Thought for 1h 3m");
    // A pre-feature turn (no run span) keeps the bare label rather than inventing a figure.
    expect(screen.getByRole("button", { name: /^Thought$/ })).toBeVisible();
  });

  it("copies the settled answer (citations stripped) and confirms, even with no tools", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "The drive is ~15 min 【13†L9-L13】." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "how long?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // A plain answer (no reasoning, no tools) still gets the icon-only copy affordance.
    const copy = await screen.findByRole("button", { name: "Copy response" });
    fireEvent.click(copy);
    // The copied text is the clean prose the owner read — the model citation is gone.
    expect(writeText).toHaveBeenCalledWith("The drive is ~15 min.");
    // It confirms by flipping its accessible name (icon swaps to a check).
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("offers copy of the text so far while the answer is still streaming", async () => {
    let resolve: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resolve = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "partial…" };
      await gate;
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(screen.getByText("partial…")).toBeInTheDocument());
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "Copy response" }));
    expect(writeText).toHaveBeenCalledWith("partial…");
    act(() => resolve());
    await screen.findByRole("button", { name: "Copied" });
  });

  it("offers play on a streaming turn and asks to follow the stream when tapped", async () => {
    const onToggle = vi.fn();
    let resolve: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resolve = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "still writing" };
      await gate;
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(
      <Harness
        d={deps({ chat: answer })}
        readAloud={{ playing: null, autoPlay: false, onToggle, onToggleAuto: vi.fn() }}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Auto-play off and nothing speaking, yet the live turn still offers play; the tap passes
    // the turn's sealed length so the player follows the stream rather than a snapshot.
    const play = await screen.findByRole("button", { name: /Read response aloud/ });
    fireEvent.click(play);
    expect(onToggle).toHaveBeenCalledWith("1", "still writing", 0);
    act(() => resolve());
    await screen.findByRole("button", { name: "Copy response" });
  });

  it("shows a read-aloud play control beside a label-less copy when read-aloud is on", async () => {
    const onToggle = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "spoken answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(
      <Harness
        d={deps({ chat: answer })}
        readAloud={{ playing: null, autoPlay: false, onToggle, onToggleAuto: vi.fn() }}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The play control sits beside the copy button, whose label is gone (icon only) to
    // make room — its accessible name still identifies it.
    const play = await screen.findByRole("button", { name: /Read response aloud/ });
    expect(play).toHaveAttribute("aria-pressed", "false");
    const copy = screen.getByRole("button", { name: "Copy response" });
    expect(copy).toHaveClass("compact");
    expect(copy.querySelector(".fb-act-copy-lab")).toBeNull();

    // A quick tap asks the parent to play this turn (positional key "1": user turn is 0).
    fireEvent.click(play);
    expect(onToggle).toHaveBeenCalledWith("1", "spoken answer", undefined);
  });

  it("renders the play control as pause for the turn that is speaking", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "now playing" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(
      <Harness
        d={deps({ chat: answer })}
        readAloud={{ playing: "1", autoPlay: false, onToggle: vi.fn(), onToggleAuto: vi.fn() }}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    const pause = await screen.findByRole("button", { name: "Pause reading aloud" });
    expect(pause).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the auto-play state and toggles auto-play on a long-press (not a tap)", async () => {
    const onToggle = vi.fn();
    const onToggleAuto = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "auto answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(
      <Harness
        d={deps({ chat: answer })}
        readAloud={{ playing: null, autoPlay: true, onToggle, onToggleAuto }}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Auto-play armed: the control reads as the auto state (long-press hint in its name).
    const ctrl = await screen.findByRole("button", { name: /Auto-play on/ });
    expect(ctrl).toHaveClass("auto");

    // A held press past the threshold flips auto-play and the trailing click is swallowed.
    vi.useFakeTimers();
    try {
      fireEvent.pointerDown(ctrl);
      act(() => vi.advanceTimersByTime(600));
      expect(onToggleAuto).toHaveBeenCalledTimes(1);
      fireEvent.pointerUp(ctrl);
      fireEvent.click(ctrl);
      expect(onToggle).not.toHaveBeenCalled();

      // A quick press (released before the threshold) is a plain tap → play this turn.
      fireEvent.pointerDown(ctrl);
      act(() => vi.advanceTimersByTime(100));
      fireEvent.pointerUp(ctrl);
      fireEvent.click(ctrl);
      expect(onToggle).toHaveBeenCalledWith("1", "auto answer", undefined);
      expect(onToggleAuto).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the pause control while a turn is still streaming so auto-play can be stopped", async () => {
    // A long turn that has started streaming text but not settled. With auto-play
    // armed it speaks as it streams, so the pause control must be reachable now —
    // not only once the turn finalizes.
    let resolveGate: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resolveGate = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "a very long answer still coming in" };
      await gate; // hold the stream open so the turn stays mid-flight
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(
      <Harness
        d={deps({ chat: answer })}
        readAloud={{ playing: "1", autoPlay: true, onToggle: vi.fn(), onToggleAuto: vi.fn() }}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The play control shows a pause (this turn is speaking) before the turn settles.
    const pause = await screen.findByRole("button", { name: "Pause reading aloud" });
    expect(pause).toHaveAttribute("aria-pressed", "true");

    // Let the turn settle so the stream generator completes cleanly.
    act(() => resolveGate());
    await screen.findByRole("button", { name: "Copy response" });
  });

  it("shows thinking and worked on one activity line, thinking through the tools", async () => {
    // A turn that reasons, runs a tool, then answers: both segments live on the
    // single foot line, and "Thinking…" persists across the tool call until the
    // answer's first token actually arrives.
    let resolveTool: () => void = () => {};
    const toolGate = new Promise<void>((r) => {
      resolveTool = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "I should search first" };
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "1 note" };
      await toolGate; // hold before the answer so we can assert the live state
      yield { type: "text_delta", text: "here you go" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what notes?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Reasoning + a finished tool, but no answer yet → still "Thinking…", and the
    // Worked segment is already on the same line.
    const thinking = await screen.findByRole("button", { name: /Thinking…/ });
    expect(screen.getByRole("button", { name: /Worked/ })).toBeInTheDocument();
    expect(thinking.closest(".fb-activity")).toBe(
      screen.getByRole("button", { name: /Worked/ }).closest(".fb-activity"),
    );

    // Let the answer arrive → thinking settles to "Thought …".
    act(() => resolveTool());
    await screen.findByRole("button", { name: /Thought/ });
    expect(screen.getByText("here you go")).toBeInTheDocument();
  });

  it("holds ghost lines in the bubble until the answer's first token", async () => {
    // A reasoning-only turn: once a thinking phase ends the foot reads "Thought for …", so
    // without the placeholder the bubble was an empty frame over that chip.
    let resolveAnswer: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resolveAnswer = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "weighing it" };
      await gate;
      yield { type: "text_delta", text: "the answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "hm?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The word stays in the node for a screen reader, clipped from view.
    const label = await screen.findByText("Thinking…", { selector: ".fb-ghost-label" });
    const pending = label.closest("output.fb-ghost");
    expect(pending).not.toBeNull();
    expect(pending?.querySelectorAll(".fb-ghost-bar[aria-hidden='true']")).toHaveLength(3);
    const bubble = pending?.closest(".bubble.ai");
    expect(bubble).not.toBeNull();
    // The strip under it keeps its rule: it no longer leads the bubble.
    expect(bubble?.querySelector(".fb-act-foot")).not.toBeNull();
    expect(bubble?.querySelector(".fb-act-foot.bare")).toBeNull();

    act(() => resolveAnswer());
    expect(await screen.findByText("the answer")).toBeInTheDocument();
    expect(document.querySelector(".fb-ghost")).toBeNull();
  });

  it("drops the ghost-line placeholder when a turn settles with no answer", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "only thoughts" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "hm?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await screen.findByRole("button", { name: /Thought/ });
    expect(document.querySelector(".fb-ghost")).toBeNull();
  });

  it("re-opens the trace when the model thinks again, keeping its answer so far", async () => {
    // Qwen Flash-Next interleaves: it writes, goes back to thinking, then writes again. The
    // text already written must stay on screen while the trace re-opens for the new phase.
    let resumeAnswer: () => void = () => {};
    const gate = new Promise<void>((r) => {
      resumeAnswer = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "first thought" };
      yield { type: "text_delta", text: "Found two orders." };
      yield { type: "reasoning_delta", text: " which one is older?" };
      await gate;
      yield { type: "text_delta", text: " The older one." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Held in the SECOND thinking phase: the answer so far is up AND the trace is live.
    expect(await screen.findByText(/Found two orders\./)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Thinking…/ })).toHaveAttribute(
        "aria-expanded",
        "true",
      ),
    );

    act(() => resumeAnswer());
    const settled = await screen.findByRole("button", { name: /Thought/ });
    await waitFor(() => expect(settled).toHaveAttribute("aria-expanded", "false"));
    expect(await screen.findByText(/The older one\./)).toBeInTheDocument();
  });

  // A chat stream the test feeds one event at a time, so each live state can be asserted.
  function scriptedStream(): {
    chat: () => AsyncGenerator<ChatEvent>;
    push: (...events: ChatEvent[]) => void;
  } {
    const queue: ChatEvent[] = [];
    let wake: () => void = () => {};
    async function* chat(): AsyncGenerator<ChatEvent> {
      for (;;) {
        while (queue.length === 0) {
          await new Promise<void>((r) => {
            wake = r;
          });
        }
        const ev = queue.shift() as ChatEvent;
        yield ev;
        if (ev.type === "done") return;
      }
    }
    return {
      chat,
      push: (...events) => {
        queue.push(...events);
        wake();
      },
    };
  }

  it("tells the owner on the turn when a looped round was retried, and when a loop ended it", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "sing" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "reasoning_delta", text: "plan it" }));
    act(() => s.push({ type: "loop_stopped", retrying: true }));
    await screen.findByText(/stuck repeating itself\. Stopped it and trying that step again/);
    act(() => s.push({ type: "text_delta", text: "The song." }));
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
    await screen.findByText(/stuck repeating itself once; that step was stopped and redone/);
  });

  it("says a turn ended on a second loop", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "sing" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    act(() => s.push({ type: "loop_stopped", retrying: true }));
    act(() => s.push({ type: "loop_stopped", retrying: false }));
    act(() => s.push({ type: "done", stop_reason: "repetition" }));
    await screen.findByText(/Stopped: the model got stuck repeating itself again/);
  });

  it("says a tool call ran past the output limit, retried and then given up on", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    act(() => s.push({ type: "loop_stopped", retrying: true, cause: "cut_off" }));
    await screen.findByText(/ran past the output limit\. Trying that step again in smaller pieces/);
    act(() => s.push({ type: "loop_stopped", retrying: false, cause: "cut_off" }));
    act(() => s.push({ type: "done", stop_reason: "error" }));
    await screen.findByText(/Stopped: a tool call ran past the output limit again/);
  });

  it("does not say again when the first cut-off round had no room to retry", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    act(() => s.push({ type: "loop_stopped", retrying: false, cause: "cut_off" }));
    act(() => s.push({ type: "done", stop_reason: "error" }));
    await screen.findByText(/Stopped: a tool call ran past the output limit\. Try asking/);
  });

  it("still says so when a turn that ended on a loop is reopened", async () => {
    const getTranscript = vi.fn(async () => [
      { role: "user" as const, content: "sing", tools: [], reasoning: "" },
      {
        role: "assistant" as const,
        content: "",
        reasoning: "plan it",
        tools: [],
        stop_reason: "repetition",
      },
    ]);
    render(<Harness d={deps({ getTranscript })} />);
    await screen.findByText(/Stopped: the model got stuck repeating itself again/);
  });

  it("still says a turn broke off when it is reopened, not only while it streams", async () => {
    // A jerv turn that ran out of engine memory read as a finished answer on reopen, because
    // only a loop's stop was replayed (2026-12-23).
    const getTranscript = vi.fn(async () => [
      { role: "user" as const, content: "draw it", tools: [], reasoning: "" },
      {
        role: "assistant" as const,
        content: "Height cap hit, rebuilding.",
        reasoning: "",
        tools: [],
        stop_reason: "kv_pool_busy",
      },
    ]);
    render(<Harness d={deps({ getTranscript })} />);
    const notes = await screen.findAllByText(/The model's memory is busy/);
    expect(notes.some((n) => n.closest(".fb-loopnote"))).toBe(true);
  });

  it("adds no failure note to a turn that finished", async () => {
    const getTranscript = vi.fn(async () => [
      { role: "user" as const, content: "hi", tools: [], reasoning: "" },
      {
        role: "assistant" as const,
        content: "Hello.",
        reasoning: "",
        tools: [],
        stop_reason: "end_turn",
      },
    ]);
    const { container } = render(<Harness d={deps({ getTranscript })} />);
    await screen.findByText("Hello.");
    expect(container.querySelector(".fb-loopnote")).toBeNull();
  });

  it("opens the trace for a call being written after the answer, and closes it with no reasoning", async () => {
    // Every call streams its arguments first (`tool_call_delta`), so the draft must not hold
    // the turn in "thinking": the trace opens for the draft. With no reasoning the landed
    // call leaves it empty, so it closes — and Worked never opens on its own (owner 2026-12-21).
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "text_delta", text: "Looking it up." }));
    await screen.findByText(/Looking it up\./);
    act(() =>
      s.push({ type: "tool_call_delta", index: 0, name: "search", text: '{"q": "x"}', chars: 10 }),
    );
    const think = await screen.findByRole("button", { name: /Thinking…/ });
    await waitFor(() => expect(think).toHaveAttribute("aria-expanded", "true"));
    expect(document.querySelector(".fb-thinking-trace")?.textContent).toContain("Writing search");

    act(() => s.push({ type: "tool_call", id: "c1", name: "search", arguments: { q: "x" } }));
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    await waitFor(() => expect(document.querySelector(".fb-draft-tail")).toBeNull());
    expect(worked).toHaveAttribute("aria-expanded", "false");
    // With no reasoning the landed call leaves the trace nothing to show: the panel closes.
    expect(document.querySelector(".fb-act-body.open")).toBeNull();
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
  });

  it("keeps the trace open when a reasoned turn's call lands", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "reasoning_delta", text: "search for it" }));
    act(() => s.push({ type: "text_delta", text: "Looking it up." }));
    act(() =>
      s.push({ type: "tool_call_delta", index: 0, name: "search", text: '{"q": "x"}', chars: 10 }),
    );
    act(() => s.push({ type: "tool_call", id: "c1", name: "search", arguments: { q: "x" } }));
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    await waitFor(() => expect(document.querySelector(".fb-draft-tail")).toBeNull());
    const think = screen.getByRole("button", { name: /Thought/ });
    expect(think).toHaveAttribute("aria-expanded", "true");
    expect(worked).toHaveAttribute("aria-expanded", "false");
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
    await screen.findByRole("button", { name: "Copy response" });
    expect(think).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps the trace open when a picture landing moves the strip to the next bubble", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "a fox" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "reasoning_delta", text: "paint a fox" }));
    act(() => s.push({ type: "text_delta", text: "Painting it now." }));
    act(() =>
      s.push(
        { type: "tool_call", id: "g1", name: "generate_image", arguments: { prompt: "a fox" } },
        { type: "tool_result", tool_call_id: "g1", ok: true, summary: "generated" },
        {
          type: "tool_view",
          tool_call_id: "g1",
          view: {
            view: "generated_image",
            surface: "inline",
            data: { image_id: "img_1", kind: "generate", prompt: "a fox", width: 768, height: 768 },
            refs: [],
          },
        },
        { type: "text_delta", text: "Here's the fox." },
      ),
    );
    await screen.findByText(/Here's the fox\./);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Thought/ })).toHaveAttribute(
        "aria-expanded",
        "true",
      ),
    );
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
    await screen.findByRole("button", { name: "Copy response" });
    expect(screen.getByRole("button", { name: /Thought/ })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("stays on the trace through answer text and tools until the turn settles", async () => {
    // Owner 2026-12-21: "stay on thinking until the turn ends and then minimize it", and
    // Worked stays closed unless he opens it.
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "reasoning_delta", text: "plan" }));
    const think = await screen.findByRole("button", { name: /Thinking…/ });
    await waitFor(() => expect(think).toHaveAttribute("aria-expanded", "true"));

    // Answer text, then a tool with no thinking in front of it: the trace stays.
    act(() => s.push({ type: "text_delta", text: "Looking it up." }));
    await screen.findByText(/Looking it up\./);
    act(() => s.push({ type: "tool_call", id: "c1", name: "search", arguments: {} }));
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    expect(think).toHaveAttribute("aria-expanded", "true");
    expect(worked).toHaveAttribute("aria-expanded", "false");

    act(() => s.push({ type: "tool_result", tool_call_id: "c1", ok: true, summary: "1 note" }));
    act(() => s.push({ type: "reasoning_delta", text: " which one?" }));
    act(() => s.push({ type: "text_delta", text: " Checking one more." }));
    act(() => s.push({ type: "tool_call", id: "c2", name: "search", arguments: {} }));
    await waitFor(() => expect(document.querySelectorAll(".fb-thinking-trace")).toHaveLength(1));
    expect(think).toHaveAttribute("aria-expanded", "true");
    expect(worked).toHaveAttribute("aria-expanded", "false");

    // Settling collapses it.
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
    await screen.findByRole("button", { name: "Copy response" });
    expect(worked).toHaveAttribute("aria-expanded", "false");
    expect(think).toHaveAttribute("aria-expanded", "false");
  });

  it("never opens Worked on its own for a turn with no thinking", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "text_delta", text: "Looking." }));
    act(() => s.push({ type: "tool_call", id: "c1", name: "search", arguments: {} }));
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    expect(worked).toHaveAttribute("aria-expanded", "false");
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
    await screen.findByRole("button", { name: "Copy response" });
    expect(worked).toHaveAttribute("aria-expanded", "false");
  });

  it("scrolls the open Worked pane to the newest step while the turn streams", async () => {
    // A long run of calls is a capped pane (styles.css .fb-steps), so the live step must
    // be scrolled into view rather than left below the fold.
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "find it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "text_delta", text: "Looking." }));
    act(() => s.push({ type: "tool_call", id: "c1", name: "search", arguments: {} }));
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    fireEvent.click(worked);
    expect(worked).toHaveAttribute("aria-expanded", "true");
    const pane = document.querySelector<HTMLDivElement>(".fb-steps");
    if (!pane) throw new Error("no Worked pane");
    Object.defineProperty(pane, "scrollHeight", { configurable: true, value: 900 });
    pane.scrollTop = 0;

    act(() => s.push({ type: "tool_result", tool_call_id: "c1", ok: true, summary: "ok" }));
    act(() => s.push({ type: "tool_call", id: "c2", name: "search", arguments: {} }));
    await waitFor(() => expect(pane.scrollTop).toBe(900));
  });

  it("folds a run of JStream calls into one row that names each call by its operation", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "jstream hi" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    act(() => s.push({ type: "text_delta", text: "Building." }));
    const calls: [string, Record<string, unknown>, string][] = [
      ["c1", { action: "describe", tool: "scene", op: "scene.create" }, "scene schema"],
      [
        "c2",
        { action: "call", tool: "scene", arguments: { op: { type: "scene.create" } } },
        "scene · ok",
      ],
    ];
    for (const [id, args, brief] of calls) {
      act(() => s.push({ type: "tool_call", id, name: "jstream", arguments: args }));
      act(() =>
        s.push({
          type: "tool_result",
          tool_call_id: id,
          ok: true,
          summary: "x",
          result_brief: brief,
        }),
      );
    }
    // Two in a row are still rows of their own.
    await waitFor(() => expect(document.querySelectorAll(".fb-step")).toHaveLength(2));
    expect(document.querySelector(".fb-step-group")).toBeNull();

    const args = { action: "call", tool: "source", arguments: { op: { type: "source.create" } } };
    act(() => s.push({ type: "tool_call", id: "c3", name: "jstream", arguments: args }));
    act(() =>
      s.push({
        type: "tool_result",
        tool_call_id: "c3",
        ok: true,
        summary: "bad font",
        result_brief: "source · error",
      }),
    );
    const group = await waitFor(() => {
      const g = document.querySelector(".fb-step-group");
      if (!g) throw new Error("no group");
      return g as HTMLElement;
    });
    const row = group.querySelector(".fb-step-row") as HTMLElement;
    expect(row.textContent).toContain("Worked in JStream");
    expect(row.textContent).toContain("3 calls");
    expect(row.textContent).toContain("1 error");
    // A refusal while the owner watches opens the group to show it.
    await waitFor(() => expect(group).toHaveClass("open"));
    const kids = [...group.querySelectorAll(".fb-step.kid")];
    expect(kids.map((k) => k.querySelector(".fb-step-op")?.textContent)).toEqual([
      "schema · scene.create",
      "scene.create",
      "source.create",
    ]);
    expect(kids.map((k) => k.querySelector(".fb-step-cnt")?.textContent ?? null)).toEqual([
      null,
      "ok",
      "error",
    ]);
    expect(kids[0]).toHaveClass("quiet");
    expect(kids[2]).toHaveClass("failed");
    expect(kids[2]?.querySelector(".fb-step-cnt")).toHaveClass("fbl-bad");
    // Its error shows without a tap, and the header's failed count agrees with the group's.
    expect(kids[2]).toHaveClass("open");
    expect(document.querySelector(".fb-act-work")?.textContent).toContain("1 failed");
    // The owner can fold it away again.
    fireEvent.click(row);
    expect(group).not.toHaveClass("open");
    expect(group.querySelector(".fb-step.kid")).toBeNull();
  });

  it("keeps the trace open for a tool called inside a thinking phase", async () => {
    // Spec #3 is only for a tool with no thinking in front of it — the trace already
    // interleaves a call made mid-thought, so Worked stays closed.
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() =>
      s.push(
        { type: "text_delta", text: "Sure." },
        { type: "reasoning_delta", text: "need a search" },
        { type: "tool_call", id: "c1", name: "search", arguments: {} },
      ),
    );
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Thinking…/ })).toHaveAttribute(
        "aria-expanded",
        "true",
      ),
    );
    expect(worked).toHaveAttribute("aria-expanded", "false");
    // The call is still out, so the chip and its trace row say what is happening now.
    expect(worked).toHaveTextContent("Working");
    expect(screen.getAllByText("Searching your notes").length).toBeGreaterThan(0);
    act(() => s.push({ type: "done", stop_reason: "end_turn" }));
    await screen.findByRole("button", { name: "Copy response" });
    // The turn ended with the call never answered: it is not happening now, so past tense.
    expect(screen.getByRole("button", { name: /Worked/ })).toBeInTheDocument();
    expect(screen.queryByText("Searching your notes")).toBeNull();
  });

  it("stops auto-toggling a section the owner toggled by hand for the rest of the turn", async () => {
    const s = scriptedStream();
    render(<Harness d={deps({ chat: s.chat })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    act(() => s.push({ type: "reasoning_delta", text: "plan" }));
    const think = await screen.findByRole("button", { name: /Thinking…/ });
    await waitFor(() => expect(think).toHaveAttribute("aria-expanded", "true"));

    // The owner closes the auto-opened trace: thinking again no longer re-opens it.
    fireEvent.click(think);
    expect(think).toHaveAttribute("aria-expanded", "false");
    act(() =>
      s.push(
        { type: "text_delta", text: "First." },
        { type: "tool_call", id: "c1", name: "search", arguments: {} },
        { type: "tool_result", tool_call_id: "c1", ok: true, summary: "ok" },
        { type: "reasoning_delta", text: "more" },
      ),
    );
    const worked = await screen.findByRole("button", { name: /Work(ed|ing)/ });
    await waitFor(() => expect(think).toHaveTextContent("Thinking…"));
    expect(think).toHaveAttribute("aria-expanded", "false");
    expect(worked).toHaveAttribute("aria-expanded", "false");

    // He opens Worked by hand: thinking resuming does not take it away, nor does settling.
    fireEvent.click(worked);
    act(() =>
      s.push({ type: "text_delta", text: " Second." }, { type: "reasoning_delta", text: "hmm" }),
    );
    await waitFor(() => expect(think).toHaveTextContent("Thinking…"));
    expect(think).toHaveAttribute("aria-expanded", "false");
    expect(worked).toHaveAttribute("aria-expanded", "true");
    act(() => s.push({ type: "text_delta", text: " Done." }, { type: "done", stop_reason: "x" }));
    await screen.findByRole("button", { name: "Copy response" });
    expect(worked).toHaveAttribute("aria-expanded", "true");
  });

  it("switches between the Thinking and Worked bodies — only one open at a time", async () => {
    // A settled turn that both reasoned and ran a tool. Tapping a segment opens its
    // body and closes the other, so the foot strip reads as one switchable view.
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "let me check" };
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "1 note" };
      yield { type: "text_delta", text: "done." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Both segments settle closed once the answer lands.
    const thinking = await screen.findByRole("button", { name: /Thought/ });
    const worked = screen.getByRole("button", { name: /Worked/ });
    await waitFor(() => expect(thinking).toHaveAttribute("aria-expanded", "false"));
    expect(worked).toHaveAttribute("aria-expanded", "false");

    // Open Thinking, then Worked: the switch carries over — Thinking closes.
    fireEvent.click(thinking);
    expect(thinking).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(worked);
    expect(worked).toHaveAttribute("aria-expanded", "true");
    expect(thinking).toHaveAttribute("aria-expanded", "false");

    // And back the other way, then a second tap on the open one closes it.
    fireEvent.click(thinking);
    expect(thinking).toHaveAttribute("aria-expanded", "true");
    expect(worked).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(thinking);
    expect(thinking).toHaveAttribute("aria-expanded", "false");
  });

  it("interleaves a tool call into the Thinking trace where it happened", async () => {
    // A turn that reasons, runs a tool, then reasons again before answering: the
    // "Thinking" disclosure weaves the tool in between the two reasoning runs (like a
    // sub-agent's trace), so heavy tool use reads as one flowing thought.
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "let me search. " };
      yield { type: "tool_call", id: "c1", name: "web_search", arguments: { query: "rust" } };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "ok" };
      yield { type: "reasoning_delta", text: "now I know." };
      yield { type: "text_delta", text: "the answer" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "rust?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    const thinking = await screen.findByRole("button", { name: /Thought/ });
    fireEvent.click(thinking);
    // The tool sits inline between the two reasoning runs, carrying its label + query.
    const tool = document.querySelector(".fb-think-tool");
    expect(tool).not.toBeNull();
    expect(tool?.textContent).toContain("Searched the web");
    expect(tool?.textContent).toContain("rust");
    // The reasoning either side of the call is preserved, in order.
    const trace = document.querySelector(".fb-thinking-trace");
    expect(trace?.textContent).toContain("let me search.");
    expect(trace?.textContent).toContain("now I know.");
  });

  it("streams a tool call being written in the Thinking trace, not the reply", async () => {
    const height = vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(480);
    onTestFinished(() => height.mockRestore());
    let release: () => void = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "reasoning_delta", text: "Let me write it. " };
      yield {
        type: "tool_call_delta",
        index: 0,
        name: "check_video",
        text: '{"html": "<canvas>\\nvar live=1;',
        chars: 9_500,
      };
      await held;
      yield { type: "done", stop_reason: "stopped" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "make it" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() =>
      expect(document.querySelector(".fb-thinking-trace")?.textContent).toContain(
        "Writing check_video",
      ),
    );
    const trace = document.querySelector(".fb-thinking-trace");
    expect(trace?.textContent).toContain("9.5k chars");
    // The slice shows as it lands and reads as written: the JSON escape is undone.
    const full = '{"html": "<canvas>\nvar live=1;';
    await waitFor(() => expect(trace?.querySelector(".fb-draft-tail")?.textContent).toBe(full));
    // Its own short window stays on the newest line as the argument grows.
    await waitFor(() =>
      expect((trace?.querySelector(".fb-draft-tail") as HTMLElement).scrollTop).toBe(480),
    );
    expect(screen.getByRole("button", { name: /Thinking/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    release();
    await waitFor(() => expect(document.querySelector(".fb-draft-tail")).toBeNull());
  });

  it("interleaves a reopened turn's tool by its persisted reasoning offset", async () => {
    // A persisted tool step carries reasoning_offset, so a reopened turn weaves the tool
    // into the same point in the thinking trace it streamed at.
    const getTranscript = vi.fn(async () => [
      { role: "user" as const, content: "why?", tools: [], reasoning: "" },
      {
        role: "assistant" as const,
        content: "the answer",
        reasoning: "first then more",
        tools: [
          {
            id: "c1",
            name: "search",
            ok: true,
            sources: [],
            reasoning_offset: "first".length,
          },
        ],
      },
    ]);
    render(<Harness d={deps({ getTranscript })} />);
    const thinking = await screen.findByRole("button", { name: /Thought/ });
    fireEvent.click(thinking);
    const trace = document.querySelector(".fb-thinking-trace");
    // The tool lands after "first" and before " then more".
    const html = trace?.textContent ?? "";
    expect(html.indexOf("first")).toBeLessThan(html.indexOf("Searched your notes"));
    expect(html.indexOf("Searched your notes")).toBeLessThan(html.indexOf("then more"));
  });

  it("shows an interrupted note for a settled spawn turn with no synthesis roster", async () => {
    // A spawn turn cut before any child settled persists a failed spawn step and no
    // subagent_synthesis view. On reopen the bubble must read as interrupted (not a blank
    // foot strip), with the friendly step label instead of the raw tool name.
    const getTranscript = vi.fn(async () => [
      { role: "user" as const, content: "spawn a review", tools: [], reasoning: "" },
      {
        role: "assistant" as const,
        content: "",
        reasoning: "spawning the review child",
        tools: [
          { id: "c1", name: "spawn_subagent", ok: false, sources: [], summary: "(interrupted)" },
        ],
      },
    ]);
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    // The calm interrupted note stands in for the missing roster.
    await screen.findByText(/Sub-agent run interrupted/);
    // The step reads with the friendly label (inline in the thinking trace AND in the
    // Worked step), not the raw "spawn_subagent".
    expect(screen.getAllByText("Spawned sub-agents").length).toBeGreaterThan(0);
    expect(screen.queryByText("spawn_subagent")).not.toBeInTheDocument();
  });

  it("replays a stored turn's reasoning as a collapsed Thinking disclosure", async () => {
    const getTranscript = vi.fn(async () => [
      { role: "user" as const, content: "why?", tools: [], reasoning: "" },
      {
        role: "assistant" as const,
        content: "the answer",
        tools: [],
        reasoning: "because of the note",
      },
    ]);
    render(<Harness d={deps({ getTranscript })} />);
    const thinking = await screen.findByRole("button", { name: /Thought/ });
    expect(thinking).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(thinking);
    expect(document.querySelector(".fb-thinking-trace")?.textContent).toBe("because of the note");
  });

  it("expands the Worked disclosure to a step whose source card opens the cited note", async () => {
    const onOpenNote = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary:
          "- note abc-1 [general] 2026-06-12: I was <mark>born</mark> March 19, 1986\n" +
          "- note def-2 [general] 2026-01-02: My name is Jeff",
      };
      yield { type: "text_delta", text: "You were born March 19, 1986." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} onOpenNote={onOpenNote} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "when born?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The answer stays visible; the "Worked" line carries the source count.
    const worked = await screen.findByRole("button", { name: /Worked/ });
    expect(worked).toHaveTextContent("2 sources");
    // The answer prose stays visible (Markdown may split it across nodes).
    expect(document.querySelector(".bubble.ai")?.textContent).toContain(
      "You were born March 19, 1986.",
    );

    // Expand the disclosure, then the step, and the source card opens the note.
    fireEvent.click(worked);
    expect(worked).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByText("Searched your notes"));
    fireEvent.click(screen.getByText("I was born March 19, 1986"));
    expect(onOpenNote).toHaveBeenCalledWith("abc-1");
  });

  it("expands and collapses the Worked disclosure in place, answer always visible", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "1 note" };
      yield { type: "text_delta", text: "Here you go." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    const worked = await screen.findByRole("button", { name: /Worked/ });
    // No flip, no hidden face: the answer is present throughout, the disclosure
    // just toggles aria-expanded on the same button.
    expect(screen.getByText("Here you go.")).toBeInTheDocument();
    expect(worked).toHaveAttribute("aria-expanded", "false");
    expect(document.querySelector(".fb-front")).toBeNull();

    fireEvent.click(worked);
    expect(worked).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Here you go.")).toBeInTheDocument();

    fireEvent.click(worked);
    expect(worked).toHaveAttribute("aria-expanded", "false");
  });

  it("drills a step down to what the agent sent, and copies the raw text", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: { query: "born", limit: 8 } };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "- note abc-1 [general] 2026-06-12: I was <mark>born</mark> March 19, 1986",
      };
      yield { type: "text_delta", text: "March 19, 1986." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "when born?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    fireEvent.click(await screen.findByRole("button", { name: /Worked/ }));
    fireEvent.click(screen.getByText("Searched your notes"));
    // ⟲ The arguments used to render unconditionally, above the result, so every step
    // opened onto a JSON dump of its own request before the owner reached what it did.
    // They are one disclosure now, with the verbatim payload, and neither is what he
    // opens a step for.
    expect(document.querySelector(".fb-args-row")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "what the agent sent" }));
    // The arguments the call went out with, one level deep. The query also rides the
    // collapsed row inline, so scope the assertion to the <dd> value.
    expect(document.querySelector(".fb-args-row dd")?.textContent).toBe("born");
    expect(screen.getByText("limit")).toBeInTheDocument();
    // And the verbatim backend text, mark tags stripped, which copies.
    fireEvent.click(screen.getByRole("button", { name: "copy raw result" }));
    expect(writeText).toHaveBeenCalledWith(
      "- note abc-1 [general] 2026-06-12: I was born March 19, 1986",
    );
  });

  it("auto-opens a failed step and shows its error text in the danger tone", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "read_note", arguments: { note_id: "0c41" } };
      yield { type: "tool_result", tool_call_id: "c1", ok: false, summary: "note 0c41 not found" };
      yield { type: "text_delta", text: "I couldn't find that note." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read 0c41" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The Worked line flags the failure; the failed step is open without a tap.
    const worked = await screen.findByRole("button", { name: /Worked/ });
    expect(worked).toHaveTextContent("1 failed");
    fireEvent.click(worked);
    const step = document.querySelector(".fb-step.err");
    expect(step).not.toBeNull();
    expect(step?.querySelector(".fb-step-row")).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("note 0c41 not found")).toHaveClass("err");
  });

  it("drives the status line through the turn and drops the floating dots", async () => {
    let releaseStart!: () => void;
    let releaseTool!: () => void;
    const startGate = new Promise<void>((r) => {
      releaseStart = r;
    });
    const toolGate = new Promise<void>((r) => {
      releaseTool = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      await startGate;
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      await toolGate;
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "2 notes" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what labs?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Before any event: thinking, and no old in-bubble "…".
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Thinking"));
    expect(document.querySelector(".fb-typing")).toBeNull();

    releaseStart();
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toContain("Searching your notes"),
    );

    releaseTool();
    // The tool label is pinned for a beat (TOOL_HOLD_MS); give the finish room to
    // land once the hold elapses.
    // A clean finish shows no line at all once the hold elapses.
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull(), { timeout: 2000 });
  });

  it("lets a model load take the line over from the turn's own phase", async () => {
    // Precedence, and the reason the whole thing exists: while the weights are being read
    // in, the turn is NOT thinking — nothing can move until the model is resident — so the
    // transcript-derived label is simply wrong for that minute.
    let release!: () => void;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      await gate;
      yield { type: "done", stop_reason: "end_turn" };
    }
    const load = { model: "gpt-oss-120b", at_ms: Date.now(), percent: 0.6 };
    const { rerender } = render(<Harness d={deps({ chat: answer })} modelLoad={load} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what labs?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Loading"));
    expect(screen.getByRole("status").textContent).toContain("gpt-oss-120b");
    expect(screen.getByRole("status").textContent).not.toContain("Thinking");

    // The weights land: the line hands back to whatever the turn is actually doing.
    rerender(<Harness d={deps({ chat: answer })} modelLoad={null} />);
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Thinking"));

    release();
  });

  it("says a model is loading even with no turn running", async () => {
    // The duplicate of what the vitals surface reports, and deliberately so: a load the
    // owner kicked off from Settings — or one the worker started — is the reason the next
    // thing they type will sit there, and saying so BEFORE they type it is the point.
    render(
      <Harness
        d={deps({})}
        modelLoad={{ model: "gpt-oss-120b", at_ms: Date.now(), percent: 0.12 }}
      />,
    );
    await waitFor(() => screen.getByLabelText("Conversation"));

    const line = await screen.findByRole("status");
    expect(line.textContent).toContain("Loading gpt-oss-120b");
    expect(line.textContent).toContain("12%");
  });

  it("pins a tool label for a beat so a fast call is readable, swapping on a new tool", () => {
    vi.useFakeTimers();
    try {
      const tool = (label: string, emphasis: string): AgentStatus => ({
        kind: "tool",
        label,
        emphasis,
      });
      const done: AgentStatus = { kind: "done", label: "Answered · 1 tool used" };

      const { rerender } = render(<AgentStatusLine status={tool("Searching", "your notes")} />);
      expect(screen.getByRole("status").textContent).toContain("Searching your notes");

      // The tool finishes almost at once; its label must stay up, not flash away.
      rerender(<AgentStatusLine status={done} />);
      act(() => vi.advanceTimersByTime(300));
      expect(screen.getByRole("status").textContent).toContain("Searching your notes");

      // A second tool inside the window swaps the label and re-arms the hold.
      rerender(<AgentStatusLine status={tool("Reading", "a note")} />);
      expect(screen.getByRole("status").textContent).toContain("Reading a note");
      rerender(<AgentStatusLine status={done} />);
      act(() => vi.advanceTimersByTime(900));
      expect(screen.getByRole("status").textContent).toContain("Reading a note");

      // Once the full hold elapses it settles on the current status.
      act(() => vi.advanceTimersByTime(200));
      expect(screen.getByRole("status").textContent).toContain("Answered · 1 tool used");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the between-steps plan countdown with inline Stop + Continue now overrides", () => {
    const onInterrupt = vi.fn();
    const onContinueNow = vi.fn();
    const waiting: AgentStatus = {
      kind: "waiting",
      label: "Starting next step in",
      emphasis: "0:54",
    };
    render(
      <AgentStatusLine status={waiting} onInterrupt={onInterrupt} onContinueNow={onContinueNow} />,
    );
    const line = screen.getByRole("status");
    expect(line.textContent).toContain("Starting next step in");
    expect(line.textContent).toContain("0:54");
    expect(document.querySelector(".fb-status.waiting")).toBeInTheDocument();
    // Stop holds the continuation; Continue now fires the next step immediately.
    fireEvent.click(screen.getByRole("button", { name: "Continue now" }));
    expect(onContinueNow).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onInterrupt).toHaveBeenCalledTimes(1);
  });

  it("omits the Stop when the waiting status carries no interrupt handler", () => {
    render(
      <AgentStatusLine
        status={{ kind: "waiting", label: "Starting next step in", emphasis: "0:12" }}
      />,
    );
    expect(screen.getByRole("status").textContent).toContain("0:12");
    expect(screen.queryByRole("button", { name: "Stop" })).not.toBeInTheDocument();
  });

  it("says the box is loading a model, with how far in and how long it has been", () => {
    // The honesty fix. A cold 120B takes the better part of a minute to read in, and for
    // every second of it this line said "Thinking it through" with a climbing timer — the
    // agent looking hung during the heaviest work the box does.
    vi.useFakeTimers();
    try {
      vi.setSystemTime(100_000);
      const loading = (percent: number | null, sinceMs: number): AgentStatus => ({
        kind: "loading",
        label: "Loading",
        emphasis: "gpt-oss-120b",
        percent,
        sinceMs,
      });

      render(<AgentStatusLine status={loading(0.43, 88_000)} />);
      const line = screen.getByRole("status");

      expect(line.textContent).toContain("Loading gpt-oss-120b");
      expect(line.textContent).toContain("43%");
      // Counted from the LOAD's own start, not from when this line appeared.
      expect(line.textContent).toContain("12s");
      act(() => vi.advanceTimersByTime(4_000));
      expect(screen.getByRole("status").textContent).toContain("16s");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows a load with no parseable fraction as a load, never as 0%", () => {
    render(
      <AgentStatusLine
        status={{
          kind: "loading",
          label: "Loading",
          emphasis: "qwen35",
          percent: null,
          sinceMs: Date.now(),
        }}
      />,
    );
    const line = screen.getByRole("status");
    expect(line.textContent).toContain("Loading qwen35");
    expect(line.textContent).not.toContain("%");
  });

  it("shows a live elapsed timer through each phase, re-anchoring on a phase change", () => {
    vi.useFakeTimers();
    try {
      const tool = (label: string, emphasis: string): AgentStatus => ({
        kind: "tool",
        label,
        emphasis,
      });
      const thinking: AgentStatus = { kind: "thinking", label: "Thinking it through" };

      // Thinking counts too — the pill ticks the moment the turn starts.
      const { rerender } = render(<AgentStatusLine status={thinking} />);
      expect(screen.getByRole("status").textContent).toContain("0s");
      act(() => vi.advanceTimersByTime(8_000));
      expect(screen.getByRole("status").textContent).toContain("8s");

      // A tool takes over: the count re-anchors to 0s, then crosses into m+s.
      rerender(<AgentStatusLine status={tool("Using", "spawn_subagent")} />);
      expect(screen.getByRole("status").textContent).toContain("0s");
      act(() => vi.advanceTimersByTime(23_000));
      expect(screen.getByRole("status").textContent).toContain("23s");
      act(() => vi.advanceTimersByTime(5 * 60_000));
      expect(screen.getByRole("status").textContent).toContain("5m 23s");

      // A different tool re-anchors the count back to 0s.
      rerender(<AgentStatusLine status={tool("Searching", "your notes")} />);
      expect(screen.getByRole("status").textContent).toContain("Searching your notes");
      expect(screen.getByRole("status").textContent).toContain("0s");
      expect(screen.getByRole("status").textContent).not.toContain("5m");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the tool time and the running turn total, resetting the total on a new turn", () => {
    vi.useFakeTimers();
    try {
      const thinking = (turnKey: string): AgentStatus => ({
        kind: "thinking",
        label: "Thinking it through",
        turnKey,
      });
      const tool = (turnKey: string): AgentStatus => ({
        kind: "tool",
        label: "Using",
        emphasis: "spawn_subagent",
        turnKey,
      });
      const done = (turnKey: string): AgentStatus => ({
        kind: "done",
        label: "Answered · 1 tool used",
        turnKey,
      });

      // Turn A: think for a beat, then a tool takes over. Once the turn has outrun the
      // current phase, both times show — the tool's own time in parens, the turn total after.
      const { rerender } = render(<AgentStatusLine status={thinking("s1#1")} />);
      act(() => vi.advanceTimersByTime(10_000));
      rerender(<AgentStatusLine status={tool("s1#1")} />);
      act(() => vi.advanceTimersByTime(23_000));
      const a = screen.getByRole("status").textContent ?? "";
      expect(a).toContain("(23s)"); // the tool phase
      expect(a).toContain("33s"); // 10s thinking + 23s tool

      // Turn A settles, then a brand-new turn opens with the same leading tool. The old
      // single timer keyed on the phase alone, so a repeated phase kept the old count;
      // now the turn identity resets both times to zero.
      rerender(<AgentStatusLine status={done("s1#1")} />);
      rerender(<AgentStatusLine status={thinking("s1#3")} />);
      rerender(<AgentStatusLine status={tool("s1#3")} />);
      const b = screen.getByRole("status").textContent ?? "";
      expect(b).toContain("0s");
      expect(b).not.toContain("33s");
      expect(b).not.toContain("(23s)");
    } finally {
      vi.useRealTimers();
    }
  });

  it("counts the turn from its own start, not from when the line mounted", () => {
    vi.useFakeTimers();
    try {
      // The owner left the chat mid-turn and came back: the line mounts fresh, 40s into a
      // turn the server started. It used to anchor at the mount and read 0s.
      const answering: AgentStatus = {
        kind: "answering",
        label: "Writing the answer",
        turnKey: "s1#1",
        turnStartedAt: Date.now() - 40_000,
      };
      render(<AgentStatusLine status={answering} />);
      expect(screen.getByRole("status").textContent).toContain("40s");
      act(() => vi.advanceTimersByTime(5_000));
      expect(screen.getByRole("status").textContent).toContain("45s");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows only the running total while thinking, reserving the parenthesized time for tools", () => {
    vi.useFakeTimers();
    try {
      const thinking = (turnKey: string): AgentStatus => ({
        kind: "thinking",
        label: "Thinking it through",
        turnKey,
      });
      const tool = (turnKey: string): AgentStatus => ({
        kind: "tool",
        label: "Using",
        emphasis: "spawn_subagent",
        turnKey,
      });

      // A tool runs for a beat, then the agent goes back to thinking. The thinking pill
      // reads the turn total alone — no parenthesized phase time — even though the phase
      // is younger than the turn (it's the screenshot's "(6s) 1m 23s" collapsed to one).
      const { rerender } = render(<AgentStatusLine status={tool("s1#1")} />);
      act(() => vi.advanceTimersByTime(20_000));
      rerender(<AgentStatusLine status={thinking("s1#1")} />);
      act(() => vi.advanceTimersByTime(6_000));
      const text = screen.getByRole("status").textContent ?? "";
      expect(text).toContain("Thinking it through");
      expect(text).toContain("26s"); // the turn total (20s tool + 6s thinking)
      expect(text).not.toContain("(6s)"); // no per-phase parenthetical while thinking
      expect(text).not.toContain("("); // no parenthetical at all
    } finally {
      vi.useRealTimers();
    }
  });

  it("surfaces a non-inline proposal as a Review chip that opens its sheet", async () => {
    // Opening the proposal renders ProposalTree, which fetches it; hold the fetch
    // so the sheet opens without a (rejected) network call in the test.
    vi.spyOn(api, "getProposal").mockReturnValue(new Promise(() => {}));
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "propose_correction", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "staged",
        proposal: { proposal_id: "p1", kind: "intake-link" },
      };
      yield { type: "text_delta", text: "Staged it for your approval." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "name that note" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    const chip = await screen.findByRole("button", { name: /Review proposal/ });
    fireEvent.click(chip);
    // The sheet, not a list panel: the Artifacts panel stays shut.
    await waitFor(() => expect(document.querySelector(".proposal-sheet.open")).toBeInTheDocument());
    expect(screen.queryByLabelText("Artifacts")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
    expect(document.querySelector(".proposal-sheet.open")).not.toBeInTheDocument();
  });

  it("closes a proposal sheet when the owner switches to another chat", async () => {
    vi.spyOn(api, "getProposal").mockReturnValue(new Promise(() => {}));
    const listSessions = vi.fn(async () => [
      session({ id: "s1", title: "First" }),
      session({ id: "s2", title: "Second" }),
    ]);
    const getTranscript = vi.fn(
      async (id: string): Promise<TranscriptTurn[]> =>
        id === "s1"
          ? [
              {
                role: "assistant",
                content: "Drafted the link.",
                tools: [
                  {
                    id: "t1",
                    name: "draft_intake_link",
                    ok: true,
                    sources: [],
                    proposal: { proposal_id: "p1", kind: "intake-link" },
                  },
                ],
              },
            ]
          : [{ role: "assistant", content: "other chat", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript })} />);
    fireEvent.click(await screen.findByRole("button", { name: /Review proposal/ }));
    await waitFor(() => expect(document.querySelector(".proposal-sheet.open")).toBeInTheDocument());
    fireEvent.click(screen.getByText("open-sessions"));
    fireEvent.click(screen.getByText("Second"));
    await screen.findByText("other chat");
    expect(document.querySelector(".proposal-sheet.open")).not.toBeInTheDocument();
  });

  it("renders an inline approval card (not the panel chip) for an inline-able kind", async () => {
    // A correction is acted on IN the conversation: the interactive card, not a
    // navigational chip to the panel (docs/archive/INLINE_APPROVALS_PLAN.md).
    vi.spyOn(api, "getProposal").mockResolvedValue({
      id: "p1",
      kind: "correction",
      status: "staged",
      domain: "health",
      title: "Add note — HCTZ 12.5 mg",
      nodes: [
        {
          id: "n1",
          parent_id: null,
          type: "leaf",
          op: "add_note",
          label: "HCTZ",
          preview: { body: "12.5 mg daily" },
          deps: [],
          status: "pending",
        },
      ],
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "propose_correction", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "staged",
        proposal: { proposal_id: "p1", kind: "correction" },
      };
      yield { type: "text_delta", text: "Staged it." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "note that" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The inline card mounts with the proposal title and its Approve — no chip.
    expect(await screen.findByText("Add note — HCTZ 12.5 mg?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Approve/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Review proposal/ })).not.toBeInTheDocument();
  });

  it("draws a card for EVERY proposal a turn staged, not just the first", async () => {
    // The box, 2026-10-06: two address corrections staged in one turn, one card drawn
    // ("1 of 1"), and the second left unseen in `staged`.
    const detail = (id: string, title: string): ProposalDetail => ({
      id,
      kind: "correction",
      status: "staged",
      domain: "health",
      title,
      nodes: [
        {
          id: `${id}-n`,
          parent_id: null,
          type: "leaf",
          op: "add_note",
          label: title,
          preview: { body: title },
          deps: [],
          status: "pending",
        },
      ],
    });
    vi.spyOn(api, "getProposal").mockImplementation(async (id: string) =>
      id === "p1" ? detail("p1", "Rosado's address") : detail("p2", "Barochia's address"),
    );
    async function* answer(): AsyncGenerator<ChatEvent> {
      for (const id of ["p1", "p2"]) {
        yield { type: "tool_call", id: `c-${id}`, name: "propose_correction", arguments: {} };
        yield {
          type: "tool_result",
          tool_call_id: `c-${id}`,
          ok: true,
          summary: "staged",
          proposal: { proposal_id: id, kind: "correction" },
        };
      }
      yield { type: "text_delta", text: "Staged both." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "both" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    expect(await screen.findByLabelText("Proposal: Rosado's address")).toBeInTheDocument();
    expect(await screen.findByLabelText("Proposal: Barochia's address")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Approve/ })).toHaveLength(2);
  });

  it("a [^1] citation in the answer opens the cited source note", async () => {
    const onOpenNote = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "1",
        sources: [{ note_id: "n7", domain: "general", snippet: "born then" }],
      };
      yield { type: "text_delta", text: "You were born then.[^1]" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} onOpenNote={onOpenNote} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "when born?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    fireEvent.click(await screen.findByRole("button", { name: "1" }));
    expect(onOpenNote).toHaveBeenCalledWith("n7");
  });

  it("a [^1] citation resolving to a surfaced entity opens that entity", async () => {
    // The screenshot case: a fact-graph answer (read_entity → entity, zero notes)
    // cites its source with [^n]. The entity is a citable target now, so the marker
    // taps through to the entity rather than rendering as a dead superscript.
    const onOpenEntity = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "read_entity", arguments: { entity_id: "me" } };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "Me",
        entities: [
          {
            kind: "entity",
            entity_id: "me",
            label: "Me",
            domain: "general",
            facts: ["Jeff's birth date is 1986-03-19"],
          },
        ],
      };
      yield { type: "text_delta", text: "You were born in 1986.[^1]" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} onOpenEntity={onOpenEntity} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "when born?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    fireEvent.click(await screen.findByRole("button", { name: "1" }));
    expect(onOpenEntity).toHaveBeenCalledWith("me");
  });

  it("linkifies a named entity inline and opens it on tap", async () => {
    const onOpenEntity = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "find_entity", arguments: { name: "odette" } };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "1",
        entities: [{ kind: "entity", entity_id: "e9", label: "Odette", domain: "general" }],
      };
      yield { type: "text_delta", text: "That is Odette." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} onOpenEntity={onOpenEntity} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "who is odette?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Once the name lands in the prose it's linked inline (md-entity); the same
    // entity also sits in its Worked step, so disambiguate to the inline link.
    await waitFor(() =>
      expect(
        screen
          .getAllByRole("button", { name: "Odette" })
          .some((b) => b.classList.contains("md-entity")),
      ).toBe(true),
    );
    const inline = screen
      .getAllByRole("button", { name: "Odette" })
      .find((b) => b.classList.contains("md-entity"));
    fireEvent.click(inline as HTMLElement);
    expect(onOpenEntity).toHaveBeenCalledWith("e9");
  });

  it("surfaces an entity the answer never names as a link in the Worked step", async () => {
    const onOpenEntity = vi.fn();
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "find_entity", arguments: { name: "odette" } };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "- Odette [Person] (general) id=e9",
        entities: [{ kind: "entity", entity_id: "e9", label: "Odette", domain: "general" }],
      };
      yield { type: "text_delta", text: "Found one match in your notes." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} onOpenEntity={onOpenEntity} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "who is odette?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Not a loose pill under the prose: the entity is a tappable link inside the
    // step that resolved it, reached through the Worked drop-down.
    const chip = await screen.findByRole("button", { name: "Odette" });
    expect(chip).toHaveClass("entity-chip");
    expect(chip.closest(".fb-act-body")).not.toBeNull();
    fireEvent.click(chip);
    expect(onOpenEntity).toHaveBeenCalledWith("e9");
    // The raw id stays out of sight behind the "raw result" rung.
    expect(screen.queryByText(/id=e9/)).toBeNull();
  });

  it("caps a read_entity step's chip wall and reveals the rest on tap", async () => {
    // A richly-connected entity surfaces many related entities as chips (one per
    // relationship edge); the step shows a bounded set with a "+N more" toggle so it
    // reads calm, then reveals the rest in place — nothing is lost.
    const onOpenEntity = vi.fn();
    const many = Array.from({ length: 10 }, (_, i) => ({
      kind: "entity" as const,
      entity_id: `e${i}`,
      label: `Ent${i}`,
      domain: "general" as const,
    }));
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "read_entity", arguments: { entity_id: "me" } };
      yield { type: "tool_result", tool_call_id: "c1", ok: true, summary: "Me", entities: many };
      yield { type: "text_delta", text: "Here is what I found." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} onOpenEntity={onOpenEntity} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "who am i?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Only the first six chips render; the overflow hides behind "+4 more".
    const more = await screen.findByRole("button", { name: "+4 more" });
    expect(screen.getByRole("button", { name: "Ent5" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ent6" })).toBeNull();

    // Tapping the toggle reveals the rest in place; each stays tappable.
    fireEvent.click(more);
    fireEvent.click(await screen.findByRole("button", { name: "Ent9" }));
    expect(onOpenEntity).toHaveBeenCalledWith("e9");
  });

  it("holds the bubble until the answer text begins — tools alone show only status", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "find_entity", arguments: { name: "odette" } };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "- Odette [Person] (general) id=e9",
        entities: [{ kind: "entity", entity_id: "e9", label: "Odette", domain: "general" }],
      };
      await gate; // a tool ran, but the answer text hasn't been written yet
      yield { type: "text_delta", text: "Found one match." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "who is odette?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Mid-stream with only a tool run: no bubble, no Worked drop, no entity —
    // the status line above the omnibox carries it instead.
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Looking up"));
    expect(screen.queryByRole("button", { name: /Worked/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Odette" })).toBeNull();

    // Once the answer text lands, the bubble appears with its Worked drop, and
    // the unnamed entity is a link inside it.
    release();
    await waitFor(() => expect(screen.getByRole("button", { name: /Worked/ })).toBeInTheDocument());
    expect(await screen.findByRole("button", { name: "Odette" })).toHaveClass("entity-chip");
  });

  it("never marks the prose when a verdict fails — the owner's ruling, 2026-10-06", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "1",
        sources: [{ note_id: "n1", domain: "general", snippet: "cholesterol labs" }],
      };
      yield { type: "text_delta", text: "The roof needs replacing soon." };
      yield { type: "done", stop_reason: "end_turn" };
      yield {
        type: "verdict",
        passed: false,
        score: 0,
        issues: ["claim not grounded in retrieved sources: The roof needs replacing soon."],
        ungrounded_claims: ["The roof needs replacing soon."],
      };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what's up?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() =>
      expect(screen.getByText("The roof needs replacing soon.")).toBeInTheDocument(),
    );
    // No amber underline, no ⚠ beside the claim, no stray ⚠ at the bubble's end.
    expect(screen.queryByRole("button", { name: "unverified claim" })).toBeNull();
    expect(document.querySelector(".md-claim")).toBeNull();
    expect(document.querySelector(".md-flag-fallback")).toBeNull();
    // And a retrieved answer still never wears the general-knowledge chip.
    expect(document.querySelector(".fb-genknow")).toBeNull();
  });

  it("renders no flag on a grounded turn (verdict passes / is absent)", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "search", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "1",
        sources: [{ note_id: "n1", domain: "general", snippet: "cholesterol labs" }],
      };
      yield { type: "text_delta", text: "Your cholesterol is elevated." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "labs?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() =>
      expect(screen.getByText("Your cholesterol is elevated.")).toBeInTheDocument(),
    );
    expect(screen.queryByRole("button", { name: "unverified claim" })).toBeNull();
    // A grounded turn highlights no claim text either.
    expect(document.querySelector(".md-claim")).toBeNull();
  });

  it("shows a neutral 'general knowledge' chip on a no-retrieval answer, not an amber flag", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "Jeff is a short form of Jeffrey." };
      yield { type: "done", stop_reason: "end_turn" };
      yield { type: "general_knowledge" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what is jeff?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The calm neutral provenance note renders — and is steel/info, NOT the amber
    // warning flag (DESIGN.md: info=steel, warning=amber).
    const note = await screen.findByText(/From general knowledge — not your notes/);
    expect(note).toHaveClass("fb-genknow");
    // Distinct from the amber "unverified claim" flag — that must not appear.
    expect(screen.queryByRole("button", { name: "unverified claim" })).toBeNull();
    expect(document.querySelector(".md-flag")).toBeNull();
  });

  it("shows neither chip on a grounded (retrieved) answer", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "tool_call", id: "c1", name: "find_entity", arguments: {} };
      yield {
        type: "tool_result",
        tool_call_id: "c1",
        ok: true,
        summary: "1",
        entities: [{ kind: "entity", entity_id: "e1", label: "Jeff", domain: "general" }],
      };
      yield { type: "text_delta", text: "Your name is Jeff." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what is my name?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The entity "Jeff" linkifies inline, splitting the prose across nodes — assert
    // on the bubble's text content, as the other entity tests do.
    await waitFor(() =>
      expect(document.querySelector(".bubble.ai")?.textContent).toContain("Your name is Jeff."),
    );
    // A grounded retrieval shows no provenance chip and no amber flag.
    expect(screen.queryByText(/From general knowledge/)).toBeNull();
    expect(document.querySelector(".fb-genknow")).toBeNull();
    expect(screen.queryByRole("button", { name: "unverified claim" })).toBeNull();
  });

  // --- the notes-grounding flag belongs to a notes persona ------------------------------
  // On the box a jerv turn ended in three amber ⚠ reading "Not in your notes". jerv reads no
  // notes; the flags were the ARITHMETIC check's untraced numbers worded as a notes check,
  // and each stranded at the bubble's end because a number never meets a sentence boundary.

  function verdictTurn(kind: "grounding" | "arithmetic" | undefined, text: string, claim: string) {
    return async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text };
      yield { type: "done", stop_reason: "end_turn" };
      yield {
        type: "verdict",
        passed: false,
        score: 0,
        ungrounded_claims: [claim],
        ...(kind ? { kind } : {}),
      };
    };
  }

  async function sendOn(d: FullBrainDeps, mode: ConvMode, text: string) {
    render(<Harness d={d} mode={mode} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "q" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(document.querySelector(".bubble.ai")?.textContent).toContain(text));
  }

  it("shows no notes-grounding flag on a jerv conversation", async () => {
    const text = "The roof needs replacing soon.";
    await sendOn(
      deps({
        listSessions: vi.fn(async () => [session({ agent: "jerv", domain_scopes: [] })]),
        // No `kind`: an older server's verdict is a grounding one, and still not for jerv.
        chat: verdictTurn(undefined, text, text),
      }),
      "research",
      text,
    );
    expect(document.querySelector(".md-flag")).toBeNull();
    expect(document.querySelector(".md-claim")).toBeNull();
  });

  it("shows no arithmetic flag on a jerv conversation either", async () => {
    // The owner's ruling: no ⚠ at all on a persona that reads no notes.
    const text = "Your biweekly check is $5,030.40 before tax.";
    await sendOn(
      deps({
        listSessions: vi.fn(async () => [session({ agent: "jerv", domain_scopes: [] })]),
        chat: verdictTurn("arithmetic", text, "5,030.40"),
      }),
      "research",
      text,
    );
    expect(document.querySelector(".md-flag")).toBeNull();
    expect(document.querySelector(".md-claim")).toBeNull();
  });

  const codeRun = (code: string, ok: boolean, index?: number) => ({
    view: "code_run",
    surface: "inline" as const,
    data: {
      language: "python",
      code,
      result: ok ? "82" : null,
      ok,
      ...(index ? { computation_index: index } : {}),
    },
    refs: [],
  });

  function christmasTurn(index: number | undefined, marker: string) {
    return vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        { role: "user", content: "how long until christmas?", tools: [] },
        {
          role: "assistant",
          content: `82 days${marker} until Christmas, and two runs to get there.`,
          tools: [
            {
              id: "c1",
              name: "run_python",
              ok: true,
              sources: [],
              summary: "NameError",
              view: codeRun("print(christmas - today)", false),
            },
            {
              id: "c2",
              name: "run_python",
              ok: true,
              sources: [],
              summary: "82",
              view: codeRun("print((date(2026, 12, 25) - date(2026, 10, 4)).days)", true, index),
            },
          ],
        },
      ],
    );
  }

  it("resolves [=n] by the index the backend stamped, skipping a failed run", async () => {
    // The backend handed the model `[=1]` for the run that worked and gave the failed one
    // no number; the persisted view carries that index, and the surface resolves by it.
    render(<Harness d={deps({ getTranscript: christmasTurn(1, "[=1]") })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    const chip = await screen.findByRole("button", { name: /show the working/ });
    expect(chip.textContent).toBe("\u01921");
    fireEvent.click(chip);
    const panel = await screen.findByRole("dialog", { name: "how this number was worked out" });
    expect(panel.textContent).toContain("date(2026, 12, 25)");
    expect(panel.textContent).not.toContain("christmas - today");
  });

  it("mounts a computation's popover beside the chat, not inside it", async () => {
    // The chat is transformed while a reply streams (its sub-pixel shift), and anything
    // `position: fixed` inside a transformed box is placed against that box, not the screen.
    render(<Harness d={deps({ getTranscript: christmasTurn(1, "[=1]") })} />);
    const chat = await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.click(await screen.findByRole("button", { name: /show the working/ }));
    const panel = await screen.findByRole("dialog", { name: "how this number was worked out" });
    expect(chat.contains(panel)).toBe(false);
    expect(chat.querySelector(".fb-calc-scrim")).toBeNull();
    expect(panel.closest(".fullbrain")).toBe(chat.closest(".fullbrain"));
  });

  it("keeps the count-every-call numbering on an older turn with no stamped index", async () => {
    // Before the index existed the model counted every code_run call, the failed one too,
    // so this turn's `[=2]` meant the second CALL. Renumbering it by success would point it
    // at nothing (or, with more calls, at the wrong working).
    render(<Harness d={deps({ getTranscript: christmasTurn(undefined, "[=2]") })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    const chips = await screen.findAllByRole("button", { name: /show the working/ });
    expect(chips).toHaveLength(1);
    fireEvent.click(chips[0] as HTMLElement);
    const panel = await screen.findByRole("dialog", { name: "how this number was worked out" });
    expect(panel.textContent).toContain("date(2026, 12, 25)");
  });

  it("a send with no chosen session surfaces the picker instead", async () => {
    const chat = vi.fn(noChat);
    render(<Harness d={deps({ listSessions: vi.fn(async () => []), chat })} />);
    await waitFor(() => screen.getByText(/Choose a session/));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    expect(chat).not.toHaveBeenCalled();
    expect(document.querySelector(".panel.left.open")).toBeInTheDocument();
  });

  it("uploads staged files, sends their ids, and chips them on the user bubble", async () => {
    const calls: ChatRequest[] = [];
    const uploadChatAttachment = vi.fn(async (_sid: string, file: File) => ({
      id: `att-${file.name}`,
      filename: file.name,
      media_type: file.type,
      size_bytes: file.size,
    }));
    async function* answer(body: ChatRequest): AsyncGenerator<ChatEvent> {
      calls.push(body);
      yield { type: "text_delta", text: "read it" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const file = new File(["x"], "scan.png", { type: "image/png" });
    render(<Harness d={deps({ chat: answer, uploadChatAttachment })} files={[file]} />);
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what is this?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The file uploaded to the active session, and its id rode the chat body.
    await waitFor(() => expect(uploadChatAttachment).toHaveBeenCalledWith("s1", file));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]?.attachment_ids).toEqual(["att-scan.png"]);

    // The user bubble chips the attachment above the message text.
    expect(await screen.findByText("scan.png")).toBeInTheDocument();
    expect(document.querySelector(".bubble.me .att-chip")).not.toBeNull();
  });

  it("replays persisted user-turn attachments as bubble chips", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        {
          role: "user",
          content: "how does my LDL compare?",
          tools: [],
          attachments: [
            { id: "a1", filename: "panel.pdf", media_type: "application/pdf", size_bytes: 2048 },
          ],
        },
        { role: "assistant", content: "Your LDL is down 16%.", tools: [] },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(await screen.findByText("panel.pdf")).toBeInTheDocument();
    expect(document.querySelector(".bubble.me .att-pdf")).not.toBeNull();
  });

  it("shows a shelved file as an added line, never a chip in the bubble", async () => {
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [
        {
          role: "user",
          content: "cast the beach video",
          tools: [],
          attachments: [
            {
              id: "v1",
              filename: "beach.mp4",
              media_type: "video/mp4",
              size_bytes: 9,
              shelved: true,
            },
          ],
        },
        { role: "assistant", content: "It's up.", tools: [] },
      ],
    );
    render(<Harness d={deps({ getTranscript })} />);
    await screen.findByText("It's up.");
    const line = document.querySelector(".fb-shelved-line");
    expect(line?.textContent).toBe("You added beach.mp4 to Artifacts");
    expect(document.querySelector(".bubble.me .att-chips")).toBeNull();
    expect(screen.getByText("cast the beach video")).toBeInTheDocument();
  });

  it("shelves the open chat's own artifacts, and the next chat's when the owner switches", async () => {
    const listSessions = vi.fn(async () => [
      session({ id: "s1", title: "First" }),
      session({ id: "s2", title: "Second" }),
    ]);
    const getTranscript = vi.fn(
      async (id: string): Promise<TranscriptTurn[]> =>
        id === "s1"
          ? [
              {
                role: "user",
                content: "draw me a fox",
                tools: [],
                attachments: [
                  { id: "a1", filename: "ref.png", media_type: "image/png", size_bytes: 9 },
                ],
              },
              {
                role: "assistant",
                content: "Here.",
                tools: [
                  {
                    id: "g1",
                    name: "generate_image",
                    ok: true,
                    sources: [],
                    view: {
                      view: "generated_image",
                      surface: "inline",
                      data: { image_id: "img1", prompt: "a fox" },
                      refs: [],
                    },
                  },
                ],
              },
            ]
          : [{ role: "assistant", content: "nothing made here", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript })} />);
    await screen.findByText("Here.");
    // Not mounted before the owner first opens it: no thumbnails fetched for a shelf
    // nobody looked at.
    expect(screen.queryByLabelText("Artifacts")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("open-artifacts"));
    expect(document.querySelector(".panel.right.open")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "a fox · made in this chat" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "ref.png · you attached" })).toBeInTheDocument();

    fireEvent.click(screen.getByText("open-sessions"));
    fireEvent.click(screen.getByText("Second"));
    await screen.findByText("nothing made here");
    fireEvent.click(screen.getByText("open-artifacts"));
    expect(await screen.findByText(/Nothing here yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /a fox/ })).not.toBeInTheDocument();
  });

  it("tabs the left-swipe panel into Artifacts, Settings, Sub agents and Tasks", async () => {
    const renameSession = vi.fn(async () => {});
    const deleteSession = vi.fn(async () => {});
    const listSessions = vi.fn(async () => [
      session({ id: "s1", title: "Hurricane prep", turn_count: 4, subagent_count: 2 }),
      session({ id: "k1", title: "Poster page", agent: "jerv", parent_session_id: "s1" }),
      session({
        id: "k2",
        title: "Routes",
        agent: "jerv",
        parent_session_id: "s1",
        last_run_status: "error",
      }),
    ]);
    const getTranscript = vi.fn(
      async (id: string): Promise<TranscriptTurn[]> => [
        { role: "assistant", content: id === "s1" ? "Plan ready." : "child here", tools: [] },
      ],
    );
    render(<Harness d={deps({ listSessions, getTranscript, renameSession, deleteSession })} />);
    await screen.findByText("Plan ready.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    const tab = (name: RegExp) => within(panel).getByRole("tab", { name });
    expect(tab(/Artifacts/)).toHaveAttribute("aria-selected", "true");
    expect(within(panel).getByText(/Nothing here yet/)).toBeInTheDocument();

    fireEvent.click(tab(/Settings/));
    expect(within(panel).getByText(/Curator · started .* · 4 turns/)).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Rename" }));
    const name = within(panel).getByRole("textbox", { name: "Chat name" });
    fireEvent.change(name, { target: { value: "Storm prep" } });
    fireEvent.keyDown(name, { key: "Enter" });
    await waitFor(() => expect(renameSession).toHaveBeenCalledWith("s1", "Storm prep"));
    // Delete asks for a second tap before it does anything.
    fireEvent.click(within(panel).getByRole("button", { name: "Delete chat" }));
    expect(deleteSession).not.toHaveBeenCalled();
    expect(within(panel).getByRole("button", { name: "Tap again to delete" })).toBeInTheDocument();

    fireEvent.click(tab(/Sub agents/));
    expect(tab(/Sub agents, 2/)).toBeInTheDocument();
    expect(within(panel).getByText("Failed")).toBeInTheDocument();
    // One list: each row's chip says its state, with no heading or footnote over them.
    expect(panel.querySelectorAll(".cp-sec")).toHaveLength(0);
    expect(within(panel).queryByText(/Every sub agent/)).not.toBeInTheDocument();

    // Tasks (WIDGETS_PLAN §7): a curator chat runs nothing on its own, and says so.
    fireEvent.click(tab(/^Tasks/));
    expect(within(panel).getByText(/Nothing runs on its own here yet/)).toBeInTheDocument();
    fireEvent.click(tab(/Sub agents/));
    fireEvent.click(within(panel).getByRole("button", { name: /Poster page/ }));
    expect(await screen.findByText("child here")).toBeInTheDocument();
    expect(document.querySelector(".panel.right.open")).not.toBeInTheDocument();
  });

  it("lists the other chats this one asked and was asked by, under Sub agents", async () => {
    const relay = (over: Partial<ChatRelay>): ChatRelay => ({
      id: "r1",
      from_chat: { id: "s1", title: "Pre-trade search" },
      to: { id: "s2", title: "Launch card" },
      words: "build a new card for the launch",
      answer: "once",
      sent_by: "card",
      state: "read",
      asked_at: "2026-12-22T15:58:00Z",
      ...over,
    });
    const listed = vi.spyOn(api, "chatRelays").mockResolvedValue([
      relay({}),
      relay({
        id: "r2",
        from_chat: { id: "s3", title: "Hurricane prep" },
        to: { id: "s1", title: "Pre-trade search" },
        words: "what were the launch dates?",
        state: "done",
      }),
    ]);
    const listSessions = vi.fn(async () => [
      session({ id: "s1", title: "Pre-trade search" }),
      session({ id: "s2", title: "Launch card" }),
      session({ id: "s3", title: "Hurricane prep" }),
    ]);
    const getTranscript = vi.fn(
      async (id: string): Promise<TranscriptTurn[]> => [
        { role: "assistant", content: id === "s1" ? "Asked it." : "card chat", tools: [] },
      ],
    );
    render(<Harness d={deps({ listSessions, getTranscript })} />);
    await screen.findByText("Asked it.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    expect(await within(panel).findByRole("tab", { name: "Sub agents, 2" })).toBeInTheDocument();
    expect(listed).toHaveBeenCalledWith("s1");
    fireEvent.click(within(panel).getByRole("tab", { name: /Sub agents/ }));
    expect(within(panel).getByText("Other chats")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Asked by Hurricane prep: Answered" }));
    fireEvent.click(within(panel).getByRole("button", { name: "Asked Launch card: Working" }));
    expect(await screen.findByText("card chat")).toBeInTheDocument();
    vi.restoreAllMocks();
  });

  it("says what moves to Kept and what goes with the chat as Delete arms", async () => {
    vi.spyOn(api, "deletePreview").mockResolvedValue({ kept: 1, images: 3, tracks: 1, videos: 0 });
    const listSessions = vi.fn(async () => [session({ id: "s1", title: "Old plan" })]);
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "Done.", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript })} />);
    await screen.findByText("Done.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    fireEvent.click(within(panel).getByRole("button", { name: "Delete chat" }));
    expect(
      await within(panel).findByText(
        "1 kept artifact moves to Kept. 3 pictures and 1 track go with it for good.",
      ),
    ).toBeInTheDocument();
    vi.restoreAllMocks();
  });

  it("archives from Settings and closes, and Unarchive reads back at once", async () => {
    const archiveSession = vi.fn(async () => {});
    const unarchiveSession = vi.fn(async () => {});
    const listSessions = vi.fn(async () => [session({ id: "s1", title: "Old plan" })]);
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "Done.", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript, archiveSession, unarchiveSession })} />);
    await screen.findByText("Done.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    fireEvent.click(within(panel).getByRole("button", { name: "Archive now" }));
    await waitFor(() => expect(archiveSession).toHaveBeenCalledWith("s1"));
    expect(document.querySelector(".panel.right.open")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("open-artifacts"));
    fireEvent.click(await within(panel).findByRole("button", { name: "Unarchive" }));
    await waitFor(() => expect(unarchiveSession).toHaveBeenCalledWith("s1"));
    expect(await within(panel).findByRole("button", { name: "Archive now" })).toBeInTheDocument();
  });

  it("sets a chat's retention in Settings, forever by default, and puts it back on a refusal", async () => {
    // The server's copy: a reload after a save reads back what was stored.
    // Active yesterday, so 30 days on is always ahead: a fixed date made this a time bomb.
    const yesterday = new Date(Date.now() - 86_400_000).toISOString();
    let row = session({ id: "s1", title: "Plan", last_active_at: yesterday });
    const setSessionPolicy = vi.fn(async (_id: string, p: SessionPolicy) => {
      row = { ...row, ...p };
    });
    const listSessions = vi.fn(async () => [row]);
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "Done.", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript, setSessionPolicy })} />);
    await screen.findByText("Done.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    expect(within(panel).getByRole("button", { name: /^Keep this chat/ })).toHaveTextContent(
      "Forever",
    );
    fireEvent.click(within(panel).getByRole("button", { name: /^Keep this chat/ }));
    const keep = within(panel).getByRole("group", { name: "Keep this chat" });
    expect(within(keep).getByRole("button", { name: "Forever" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(within(panel).queryByRole("group", { name: "When it runs out" })).toBeNull();

    fireEvent.click(within(keep).getByRole("button", { name: "30 days" }));
    await waitFor(() =>
      expect(setSessionPolicy).toHaveBeenCalledWith("s1", { retention_days: 30 }),
    );
    const then = within(panel).getByRole("group", { name: "When it runs out" });
    expect(within(then).getByRole("button", { name: "Archive it" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(within(panel).getByText(/Archives \w/)).toBeInTheDocument();
    fireEvent.click(within(then).getByRole("button", { name: "Delete it" }));
    await waitFor(() =>
      expect(setSessionPolicy).toHaveBeenCalledWith("s1", { retention_action: "delete" }),
    );
    expect(within(panel).getByText(/Deletes \w/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: /^Keep this chat/ })).toHaveTextContent(
      /30 days · deletes [A-Z]/,
    );

    setSessionPolicy.mockRejectedValueOnce(new Error("422"));
    fireEvent.click(within(keep).getByRole("button", { name: "7 days" }));
    await waitFor(() =>
      expect(within(keep).getByRole("button", { name: "30 days" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("offers Never wherever jerv could ask, and lifting it brings the search row back", async () => {
    // The server's copy: a reload after a save reads back what was stored.
    let row = session({ id: "s1", title: "Plan", could_search_chats: true });
    const setSessionPolicy = vi.fn(async (_id: string, p: SessionPolicy) => {
      row = { ...row, ...p };
    });
    const listSessions = vi.fn(async () => [row]);
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "Done.", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript, setSessionPolicy })} />);
    await screen.findByText("Done.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    fireEvent.click(within(panel).getByRole("button", { name: /^Search your past chats/ }));
    const pick = within(panel).getByRole("group", { name: "Jerv searching your past chats" });
    fireEvent.click(within(pick).getByRole("button", { name: "Never" }));
    await waitFor(() =>
      expect(setSessionPolicy).toHaveBeenCalledWith("s1", { past_chats_never: true }),
    );
    expect(within(panel).getByText(/Never\. Jerv won’t ask/)).toBeInTheDocument();
    fireEvent.click(within(pick).getByRole("button", { name: "Ask each time" }));
    await waitFor(() =>
      expect(setSessionPolicy).toHaveBeenCalledWith("s1", { past_chats_never: false }),
    );
    expect(within(panel).queryByText(/Never\. Jerv won’t ask/)).toBeNull();
  });

  it("Always allow grants the search from Settings, and Ask each time takes it back", async () => {
    let row = session({ id: "s1", title: "Plan", could_search_chats: true });
    const allow = vi.spyOn(api, "allowPastChats").mockImplementation(async () => {
      row = { ...row, past_chats_allowed: true };
    });
    const stop = vi.spyOn(api, "stopPastChats").mockImplementation(async () => {
      row = { ...row, past_chats_allowed: false };
    });
    onTestFinished(() => {
      allow.mockRestore();
      stop.mockRestore();
    });
    const listSessions = vi.fn(async () => [row]);
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "Done.", tools: [] }],
    );
    render(<Harness d={deps({ listSessions, getTranscript, setSessionPolicy: vi.fn() })} />);
    await screen.findByText("Done.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    fireEvent.click(within(panel).getByRole("button", { name: /^Search your past chats/ }));
    const pick = within(panel).getByRole("group", { name: "Jerv searching your past chats" });
    fireEvent.click(within(pick).getByRole("button", { name: "Always allow" }));
    await waitFor(() =>
      expect(within(pick).getByRole("button", { name: "Always allow" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(allow).toHaveBeenCalledWith("s1");
    fireEvent.click(within(pick).getByRole("button", { name: "Ask each time" }));
    await waitFor(() =>
      expect(within(pick).getByRole("button", { name: "Ask each time" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(stop).toHaveBeenCalledWith("s1");
  });

  it("says why Always allow was refused", async () => {
    const allow = vi
      .spyOn(api, "allowPastChats")
      .mockRejectedValue(new ApiError(409, "this chat has a public link; turn it off first"));
    onTestFinished(() => allow.mockRestore());
    const row = session({ id: "s1", title: "Plan", could_search_chats: true });
    const getTranscript = vi.fn(
      async (): Promise<TranscriptTurn[]> => [{ role: "assistant", content: "Done.", tools: [] }],
    );
    render(
      <Harness
        d={deps({ listSessions: async () => [row], getTranscript, setSessionPolicy: vi.fn() })}
      />,
    );
    await screen.findByText("Done.");
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    fireEvent.click(within(panel).getByRole("button", { name: /^Search your past chats/ }));
    const pick = within(panel).getByRole("group", { name: "Jerv searching your past chats" });
    fireEvent.click(within(pick).getByRole("button", { name: "Always allow" }));
    expect(await within(panel).findByText(/public link; turn it off/)).toBeInTheDocument();
  });

  it("keeps the typed turn out of the transcript when an attachment upload fails", async () => {
    const chat = vi.fn(noChat);
    const uploadChatAttachment = vi.fn(async () => {
      throw new Error("415");
    });
    const file = new File(["x"], "bad.bin", { type: "application/octet-stream" });
    render(<Harness d={deps({ chat, uploadChatAttachment })} files={[file]} />);
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read this" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // The upload failed before the turn started — no user bubble, no chat call.
    await waitFor(() => expect(uploadChatAttachment).toHaveBeenCalled());
    expect(chat).not.toHaveBeenCalled();
    expect(screen.queryByText("read this")).not.toBeInTheDocument();
  });

  it("creating a session from the picker opens its chat", async () => {
    const created = session({ id: "new", title: "labs", domain_scopes: ["general", "health"] });
    render(
      <Harness
        d={deps({ listSessions: vi.fn(async () => []), createSession: vi.fn(async () => created) })}
      />,
    );
    await waitFor(() => screen.getByText("＋ New chat"));
    fireEvent.click(screen.getByText("＋ New chat"));
    fireEvent.click(screen.getByRole("button", { name: /Start/ }));

    // The created session becomes active: its transcript shows and the picker
    // closes behind it. (Its name surfaces in the top bar, tested at HomeScreen.)
    await waitFor(() => expect(screen.getByLabelText("Conversation")).toBeInTheDocument());
    expect(document.querySelector(".panel.left.open")).not.toBeInTheDocument();
  });

  it("tracks live context usage from the stream's usage events", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "usage", input_tokens: 1000, output_tokens: 200, context_window: 32768 };
      yield { type: "text_delta", text: "hi" };
      // A later step reports a fuller context — the meter tracks the latest event.
      yield { type: "usage", input_tokens: 4000, output_tokens: 96, context_window: 32768 };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    // A fresh (empty) session seeds a near-empty meter from the capabilities window
    // (262144) before any turn — the context capacity shows from the start.
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("0/262144"));
    expect(screen.getByTestId("usage-base").textContent).toBe("0");

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Once the turn streams, the live usage takes over: the latest event wins
    // (4000 + 96), against the model's actual window.
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("4096/32768"));
    // ...but the carried-forward floor stays pinned to the turn's FIRST step's prompt
    // (1000), so the meter can shade it apart from the later tool growth.
    expect(screen.getByTestId("usage-base").textContent).toBe("1000");
  });

  it("reads the Memory card from the composer meter, in its units", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "usage", input_tokens: 75_000, output_tokens: 0, context_window: 1_048_576 };
      yield { type: "text_delta", text: "Done." };
      yield { type: "done", stop_reason: "end_turn" };
    }
    // The stored fill is a turn behind the live one; the card follows the meter, not it.
    const row = session({ id: "s1", context_tokens: 9000, context_window: 1_048_576 });
    render(<Harness d={deps({ listSessions: vi.fn(async () => [row]), chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("75000/1048576"));
    fireEvent.click(screen.getByText("open-artifacts"));
    const panel = document.querySelector(".panel.right") as HTMLElement;
    fireEvent.click(within(panel).getByRole("tab", { name: "Settings" }));
    expect(within(panel).getByText("73k of 1M · 7%")).toBeInTheDocument();
  });

  it("clears the context meter when the open chat changes", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "usage", input_tokens: 500, output_tokens: 10, context_window: 32768 };
      yield { type: "text_delta", text: "ok" };
      yield { type: "done", stop_reason: "end_turn" };
    }
    const sessions = [
      session({ id: "s1", title: "First" }),
      session({ id: "s2", title: "Second" }),
    ];
    render(<Harness d={deps({ listSessions: vi.fn(async () => sessions), chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("510/32768"));

    // Switching to another chat drops the prior chat's live fill (its context is its
    // own); the now-open empty session re-seeds the near-empty meter against the most
    // recent known window — the live turn's 32768, now preferred over the probe value.
    fireEvent.click(screen.getByText("open-sessions"));
    fireEvent.click(screen.getByText("Second"));
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("0/32768"));
  });

  it("restores a reopened chat's meter from its persisted context fill", async () => {
    const sessions = [
      session({ id: "s1", title: "First" }),
      // A populated chat carrying its last turn's persisted fill — the meter should
      // restore to it on reopen, not wait for the next turn (no live usage yet).
      session({ id: "s2", title: "Second", context_tokens: 9000, context_window: 32768 }),
    ];
    render(<Harness d={deps({ listSessions: vi.fn(async () => sessions) })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.click(screen.getByText("open-sessions"));
    fireEvent.click(screen.getByText("Second"));
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("9000/32768"));
    // The restored fill is the carried floor too (no transient yet, idle).
    expect(screen.getByTestId("usage-base").textContent).toBe("9000");
  });

  it("keeps the context meter present through a new session's first turn", async () => {
    // A turn that streams a partial answer then hangs — this is the window between
    // hitting send and the first usage event, where the meter must NOT blink out.
    async function* answer(_b: ChatRequest, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "thinking…" };
      await new Promise<void>((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      });
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    // Fresh session before send: the capabilities window seeds a near-empty bar.
    await waitFor(() => expect(screen.getByTestId("usage").textContent).toBe("0/262144"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Mid-turn (busy, no usage event yet): the optimistic bubbles make `messages`
    // non-empty, but the meter must STAY present (the regression this guards).
    await waitFor(() => expect(screen.getByText("thinking…")).toBeInTheDocument());
    expect(screen.getByTestId("busy").textContent).toBe("true");
    expect(screen.getByTestId("usage").textContent).toBe("0/262144");

    // Unwind the hanging turn so the test exits cleanly.
    fireEvent.click(screen.getByRole("button", { name: "stop" }));
    await waitFor(() => expect(screen.getByTestId("busy").textContent).toBe("false"));
  });

  it("Stop aborts the live turn and settles the partial answer calmly", async () => {
    let aborted = false;
    // A turn that streams a partial answer then hangs until its signal aborts —
    // exactly what the real fetch generator does when the connection is cut.
    async function* answer(_b: ChatRequest, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: "partial…" };
      await new Promise<void>((_resolve, reject) => {
        signal?.addEventListener("abort", () => {
          aborted = true;
          reject(new DOMException("aborted", "AbortError"));
        });
      });
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(screen.getByText("partial…")).toBeInTheDocument());
    expect(screen.getByTestId("busy").textContent).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "stop" }));

    // The turn unwinds: the partial text stays, the status reads a calm "Stopped"
    // (not an error), and the composer is free again.
    await waitFor(() => expect(screen.getByTestId("busy").textContent).toBe("false"));
    expect(aborted).toBe(true);
    expect(screen.getByText("partial…")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Stopped"));
    expect(document.querySelector(".fb-status.err")).not.toBeInTheDocument();
  });

  it("Stop cancels the detached run server-side, then settles calmly", async () => {
    // The turn now runs detached, so Stop must cancel by run id (aborting the fetch
    // only closes our stream). The synthetic `run` event carries that id.
    const cancelChatRun = vi.fn(async () => {});
    async function* answer(_b: ChatRequest, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "run-7" };
      yield { type: "text_delta", text: "partial…" };
      await new Promise<void>((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      });
    }
    render(<Harness d={deps({ chat: answer, cancelChatRun })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    await waitFor(() => expect(screen.getByText("partial…")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "stop" }));

    // The detached turn is canceled by its run id, and the bubble settles calmly.
    await waitFor(() => expect(cancelChatRun).toHaveBeenCalledWith("run-7"));
    await waitFor(() => expect(screen.getByTestId("busy").textContent).toBe("false"));
    expect(screen.getByText("partial…")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Stopped"));
    expect(document.querySelector(".fb-status.err")).not.toBeInTheDocument();
  });

  it("recovers from the transcript when the stream drops mid-turn (not an abort)", async () => {
    // The PWA backgrounded and the OS cut the socket: the generator throws WITHOUT an
    // abort. The detached turn finishes server-side, so the completed exchange is
    // fetched from the transcript instead of crying error. Real timers here (the poll
    // cadence is a few seconds): the generator-throw → catch → poll microtask chain
    // doesn't flush cleanly under fake timers, and this stays deterministic.
    const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => []);
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "run", run_id: "r1" };
      yield { type: "text_delta", text: "thinking it thr" };
      throw new Error("network error");
    }
    render(<Harness d={deps({ chat: answer, getTranscript })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));

    // Wait for the partial answer (the stream threw right after), then the
    // server-side turn "completes": the transcript now carries the finished exchange.
    await waitFor(() => expect(screen.getByText("thinking it thr")).toBeInTheDocument());
    getTranscript.mockResolvedValue([
      { role: "user", content: "go", tools: [] },
      { role: "assistant", content: "Here is the finished answer.", tools: [] },
    ]);

    // The recovered final answer renders; no error is ever shown. The recovery
    // poll cadence is seconds, so allow a few before asserting.
    await waitFor(
      () => expect(screen.getByText("Here is the finished answer.")).toBeInTheDocument(),
      { timeout: 10000 },
    );
    expect(screen.queryByText(/[Ss]omething went wrong/)).not.toBeInTheDocument();
    expect(document.querySelector(".fb-status.err")).not.toBeInTheDocument();
  });

  it("gives up to an error when the transcript never grows", async () => {
    // Fake timers from the start so the recovery poll's sleeps are controllable —
    // the loop is armed inside the catch, so the fakes must already be in force.
    vi.useFakeTimers();
    try {
      // The dropped stream's turn never lands server-side either — the transcript
      // stays at its pre-turn size. After the ceiling, the bubble settles to error.
      const getTranscript = vi.fn(async (): Promise<TranscriptTurn[]> => []);
      async function* answer(): AsyncGenerator<ChatEvent> {
        yield { type: "run", run_id: "r1" };
        yield { type: "text_delta", text: "partial" };
        throw new Error("network error");
      }
      render(<Harness d={deps({ chat: answer, getTranscript })} />);
      // Flush the surface's async init (session list, capabilities, transcript load).
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go" } });
      fireEvent.click(screen.getByRole("button", { name: "send" }));

      // Drive the recovery poll past its ceiling (now sized to outlast the backend turn
      // cap); the transcript never grows, so it must finally settle to error.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3_720_000 + 3000);
      });

      expect(screen.getByRole("status").textContent).toContain("Something went wrong");
      expect(document.querySelector(".fb-status.err")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("resolveSelectionClamp", () => {
  // A minimal transcript: two conversation bubbles in the chat box, plus a side
  // panel whose text is outside it. Detached from document — `contains`/`closest`
  // work on a detached tree, so no cleanup is needed.
  function fixture() {
    const root = document.createElement("div");
    root.innerHTML = `
      <main class="fb-chat">
        <div class="bubble me"><span id="u">hi there</span></div>
        <div class="bubble ai"><span id="a">the answer</span></div>
      </main>
      <aside class="panel"><span id="p">panel text</span></aside>`;
    const q = (id: string) => root.querySelector(`#${id}`) as HTMLElement;
    return {
      chat: root.querySelector(".fb-chat") as HTMLElement,
      user: q("u"),
      userBubble: root.querySelector(".bubble.me") as HTMLElement,
      ai: q("a"),
      aiBubble: root.querySelector(".bubble.ai") as HTMLElement,
      panel: q("p"),
    };
  }

  it("keeps a selection confined to one bubble, recording it as the origin", () => {
    const f = fixture();
    expect(resolveSelectionClamp(f.chat, f.user, f.user, false, null)).toEqual({
      kind: "keep",
      bubble: f.userBubble,
    });
  });

  it("clamps a Select-all spill back to the bubble it began in", () => {
    const f = fixture();
    // Long-press anchored in the user bubble; "Select all" then spans into the agent turn.
    const decision = resolveSelectionClamp(f.chat, f.user, f.ai, false, f.userBubble);
    expect(decision).toEqual({ kind: "clamp", bubble: f.userBubble });
  });

  it("clamps to the anchor's bubble when there is no recorded origin", () => {
    const f = fixture();
    const decision = resolveSelectionClamp(f.chat, f.ai, f.user, false, null);
    expect(decision).toEqual({ kind: "clamp", bubble: f.aiBubble });
  });

  it("resets on a collapsed (empty) selection", () => {
    const f = fixture();
    expect(resolveSelectionClamp(f.chat, f.user, f.user, true, f.userBubble)).toEqual({
      kind: "reset",
    });
  });

  it("clamps a whole-page Select all whose ends both fall outside the chat", () => {
    const f = fixture();
    // Select all from a long-press runs from the page header to the composer: neither end
    // is in the chat, but the selection still covers the bubble the long-press began in.
    expect(resolveSelectionClamp(f.chat, f.panel, f.panel, false, f.aiBubble, true)).toEqual({
      kind: "clamp",
      bubble: f.aiBubble,
    });
  });

  it("leaves an outside selection alone once it no longer covers the origin bubble", () => {
    const f = fixture();
    expect(resolveSelectionClamp(f.chat, f.panel, f.panel, false, f.aiBubble, false)).toEqual({
      kind: "reset",
    });
  });

  it("resets an outside selection whose origin bubble has left the chat", () => {
    const f = fixture();
    f.aiBubble.remove();
    expect(resolveSelectionClamp(f.chat, f.panel, f.panel, false, f.aiBubble, true)).toEqual({
      kind: "reset",
    });
  });

  it("leaves a selection outside the conversation alone, dropping any stale origin", () => {
    const f = fixture();
    // A selection wholly in the side panel must not be hijacked back into a chat bubble.
    expect(resolveSelectionClamp(f.chat, f.panel, f.panel, false, f.userBubble)).toEqual({
      kind: "reset",
    });
  });
});

describe("selectScope", () => {
  it("selects a reply without its Thought / Worked foot", () => {
    document.body.innerHTML = `
      <div class="bubble ai"><p>the answer</p>
        <div class="fb-act-foot"><div class="fb-activity">Thought for 9s Worked</div>
          <div class="fb-act-body">the trace</div></div></div>`;
    const sel = document.getSelection() as Selection;
    selectScope(sel, document.querySelector(".bubble") as HTMLElement);
    expect(sel.toString().trim()).toBe("the answer");
    selectScope(sel, document.querySelector(".fb-act-body") as HTMLElement);
    expect(sel.toString()).toBe("the trace");
    document.body.innerHTML = "";
  });

  it("selects a bubble that is only its foot whole, not to nothing", () => {
    document.body.innerHTML = `<div class="bubble ai"><div class="fb-act-foot">ledger row</div></div>`;
    const sel = document.getSelection() as Selection;
    selectScope(sel, document.querySelector(".bubble") as HTMLElement);
    expect(sel.toString()).toBe("ledger row");
    document.body.innerHTML = "";
  });

  it("selects a bubble with no foot whole", () => {
    document.body.innerHTML = `<div class="bubble me"><span>hi there</span></div>`;
    const sel = document.getSelection() as Selection;
    selectScope(sel, document.querySelector(".bubble") as HTMLElement);
    expect(sel.toString()).toBe("hi there");
    document.body.innerHTML = "";
  });
});

// Inline tool marks (binding mock docs/mocks/browse-trace/inline-tool-marks.html): where the
// model stopped to use a tool, the answer carries a quiet mark; tapping it opens Worked to
// that step. Both a reopened chat (the persisted `text_offset`) and a live one.
describe("inline tool marks", () => {
  const PRE = "I'll look it up.";
  const MID = "\n\nFound the page. Let me drive it.";
  const POST = "\n\nTomorrow there are 12 films.";
  const trace = {
    view: "browse_trace",
    surface: "inline" as const,
    refs: [],
    data: {
      site: "epictheatres.com",
      loop: "fast",
      elapsed_ms: 26400,
      pages: 1,
      steps: [],
      check: { summary: "Checked the answer against the page", answered: true, verified: true },
    },
  };

  function reopened(): TranscriptTurn[] {
    return [
      { role: "user", content: "what's on?", tools: [] },
      {
        role: "assistant",
        content: PRE + MID + POST,
        tools: [
          { id: "s1", name: "web_search", ok: true, sources: [], text_offset: 0 },
          { id: "s2", name: "web_search", ok: true, sources: [], text_offset: PRE.length },
          { id: "s3", name: "web_search", ok: true, sources: [], text_offset: PRE.length },
          {
            id: "b1",
            name: "browse",
            ok: true,
            sources: [],
            args: { goal: "showtimes" },
            result_brief: "verified · 6 steps",
            text_offset: (PRE + MID).length,
            view: trace,
          },
          // At the very end: marked too (the latest tool shows as soon as it runs).
          {
            id: "c1",
            name: "clock",
            ok: true,
            sources: [],
            text_offset: (PRE + MID + POST).length,
          },
        ],
      },
    ];
  }

  it("marks a reopened answer where each tool ran, grouped, with browse's verdict", async () => {
    render(<Harness d={deps({ getTranscript: vi.fn(async () => reopened()) })} />);
    await waitFor(() => expect(document.querySelectorAll(".tmark")).toHaveLength(3));
    const marks = [...document.querySelectorAll(".tmark")];
    expect(marks.map((m) => m.textContent)).toEqual([
      "Searched the web ×2",
      "Browsed a site · verified",
      stepLabel("clock"),
    ]);
    // Each is a row of its own between the prose it interrupted, never inside a sentence.
    expect(marks.every((m) => m.closest("p") === null)).toBe(true);
    expect(marks.every((m) => m.parentElement?.classList.contains("md-tmark-line"))).toBe(true);
    expect(marks.every((m) => !m.classList.contains("on"))).toBe(true);
    expect(document.querySelector(".fb-act-body")).not.toHaveClass("open");
  });

  it("tapping a mark opens Worked, expands its step, scrolls to it and lights it", async () => {
    const scrolled: Element[] = [];
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    try {
      render(<Harness d={deps({ getTranscript: vi.fn(async () => reopened()) })} />);
      const mark = await screen.findByRole("button", { name: /Browsed a site · verified/ });
      fireEvent.click(mark);
      expect(mark).toHaveClass("on");
      const worked = screen.getByRole("button", { name: /Worked/ });
      expect(worked).toHaveAttribute("aria-expanded", "true");
      const step = [...document.querySelectorAll(".fb-step")].find(
        (s) => s.querySelector(".fb-step-lab")?.textContent === "Browsed a site",
      ) as HTMLElement;
      expect(step).toHaveClass("open");
      // The step view renders inside it — the browse trace above the sources rung.
      expect(step.querySelector(".bt")).not.toBeNull();
      await waitFor(() => expect(step).toHaveClass("flash"));
      await waitFor(() => expect(scrolled).toContain(step));
      // The light goes out on its own.
      await waitFor(() => expect(step).not.toHaveClass("flash"), { timeout: 2500 });

      // A group opens every step it stands for, and the tint moves with the tap.
      fireEvent.click(screen.getByRole("button", { name: /Searched the web ×2/ }));
      expect(mark).not.toHaveClass("on");
      // Three searches in a row fold into one group row, which the tap opens to reach them.
      expect(document.querySelector(".fb-step-group")).toHaveClass("open");
      const searches = [...document.querySelectorAll(".fb-step.kid")];
      expect(searches.map((s) => s.classList.contains("open"))).toEqual([false, true, true]);
      expect(worked).toHaveAttribute("aria-expanded", "true");

      // Closing Worked by hand drops the mark's tint; it is the owner's toggle.
      fireEvent.click(worked);
      expect(worked).toHaveAttribute("aria-expanded", "false");
      await waitFor(() =>
        expect(screen.getByRole("button", { name: /Searched the web ×2/ })).not.toHaveClass("on"),
      );
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });

  it("marks a live answer as it streams, and the browse trace rides its step", async () => {
    async function* answer(): AsyncGenerator<ChatEvent> {
      yield { type: "text_delta", text: PRE };
      yield { type: "tool_call", id: "b1", name: "browse", arguments: { goal: "showtimes" } };
      yield {
        type: "tool_result",
        tool_call_id: "b1",
        ok: true,
        summary: "[BROWSE RESULT]",
        result_brief: "unverified · 3 steps",
      };
      yield { type: "tool_view", tool_call_id: "b1", view: trace };
      yield { type: "text_delta", text: POST };
      yield { type: "done", stop_reason: "end_turn" };
    }
    render(<Harness d={deps({ chat: answer })} />);
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what's on?" } });
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    const mark = await screen.findByRole("button", { name: /Browsed a site · unverified/ });
    expect(mark.querySelector(".v.bad")?.textContent).toBe(" · unverified");
    // A step view never renders in the bubble — only inside its step.
    const bubble = mark.closest(".bubble") as HTMLElement;
    expect(bubble.querySelector(".fb-act-body .bt")).not.toBeNull();
    expect([...bubble.querySelectorAll(".bt")].every((b) => b.closest(".fb-step"))).toBe(true);
  });
});

describe("CoderTerminal", () => {
  const run = (summary: string): ToolStep =>
    toolStep({ id: "x", name: "coder.execute", args: { title: "make" }, summary });

  it("follows a command's newest output until the reader scrolls up", async () => {
    const { rerender } = render(
      <div className="fb-shell">
        <CoderTerminal steps={[run("a")]} />
      </div>,
    );
    const box = screen.getByRole("log", { name: "Commands" });
    let height = 600;
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { value: 300, configurable: true });
    rerender(
      <div className="fb-shell">
        <CoderTerminal steps={[run("a\nb")]} />
      </div>,
    );
    // Eased down to the foot (scrollHeight − clientHeight) while the command runs.
    await waitFor(() => expect(box.scrollTop).toBe(300));
    box.scrollTop = 100;
    fireEvent.scroll(box);
    height = 900;
    rerender(
      <div className="fb-shell">
        <CoderTerminal steps={[run("a\nb\nc")]} />
      </div>,
    );
    expect(box.scrollTop).toBe(100);
  });
});

describe("deleteNote", () => {
  it("names what moves to Kept and what goes, in plain English", () => {
    const z = { kept: 0, images: 0, tracks: 0, videos: 0 };
    expect(deleteNote(z)).toBe("Tag an artifact Keep first to save it past this chat.");
    expect(deleteNote({ ...z, kept: 2, videos: 1 })).toBe(
      "2 kept artifacts move to Kept. 1 video goes with it for good.",
    );
    expect(deleteNote({ ...z, images: 1, tracks: 2, videos: 3 })).toBe(
      "Tag an artifact Keep first to save it past this chat. 1 picture, 2 tracks and 3 videos go with it for good.",
    );
  });
});
