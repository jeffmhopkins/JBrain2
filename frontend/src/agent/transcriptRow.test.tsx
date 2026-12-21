// A streamed delta must cost the turn it lands in and nothing else: a settled turn that
// renders again per delta makes streaming slower with every turn a chat gains.

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FullBrainSurface } from "./FullBrainSurface";
import type { TranscriptMessage } from "./transcript";
import type { AgentSession, ChatEvent, ChatRequest, TranscriptTurn } from "./types";
import { type FullBrain, type FullBrainDeps, useFullBrain } from "./useFullBrain";

const drawn: string[] = [];
vi.mock("./markdown", async (load) => {
  const real = await load<typeof import("./markdown")>();
  return {
    ...real,
    Markdown: (props: Parameters<typeof real.Markdown>[0]) => {
      drawn.push(props.text);
      return real.Markdown(props);
    },
  };
});

// Stands in for a card whose enact is still running when the owner moves on.
let finishEnact: (() => Promise<boolean>) | null = null;
vi.mock("./InlineProposal", async (load) => ({
  ...(await load<typeof import("./InlineProposal")>()),
  InlineProposal: ({ onOutcome }: { onOutcome: (o: string) => Promise<boolean> }) => (
    <button
      type="button"
      onClick={() => {
        finishEnact = () => onOutcome("[approved]");
      }}
    >
      approve
    </button>
  ),
}));

const SESSION: AgentSession = {
  id: "A",
  title: "A",
  status: "active",
  agent: "curator",
  domain_scopes: ["general"],
  subject_ids: [],
  created_at: "2026-06-01T00:00:00Z",
  last_active_at: "2026-06-01T00:00:00Z",
};

const OTHER: AgentSession = { ...SESSION, id: "B", title: "B" };

const turn = (role: "user" | "assistant", text: string): TranscriptTurn =>
  ({ role, content: text, tools: [] }) as unknown as TranscriptTurn;

function gated() {
  const waiting: ((e: ChatEvent | null) => void)[] = [];
  const ready: (ChatEvent | null)[] = [];
  return {
    push(e: ChatEvent | null) {
      const next = waiting.shift();
      if (next) next(e);
      else ready.push(e);
    },
    async *chat(): AsyncGenerator<ChatEvent> {
      for (;;) {
        const e = ready.length
          ? (ready.shift() ?? null)
          : await new Promise<ChatEvent | null>((r) => waiting.push(r));
        if (!e) return;
        yield e;
      }
    },
  };
}

function depsFor(over: Partial<FullBrainDeps>): FullBrainDeps {
  return {
    listSessions: vi.fn(async () => [SESSION, OTHER]),
    createSession: vi.fn(async () => SESSION),
    chatResume: async function* () {},
    sessionLiveRun: vi.fn(async () => null),
    getTranscript: vi.fn(async () => [
      turn("user", "first question"),
      turn("assistant", "the settled answer"),
    ]),
    getChatCapabilities: vi.fn(async () => ({
      supports_vision: true,
      can_analyze_images: true,
      context_window: 262144,
    })),
    ...over,
  } as unknown as FullBrainDeps;
}

function Harness({ d, onOpenNote }: { d: FullBrainDeps; onOpenNote: (id: string) => void }) {
  const fb = useFullBrain("fullbrain", d);
  return (
    <>
      {/* The host's own closure is new on every render, as HomeScreen's is. */}
      <FullBrainSurface fb={fb} onOpenNote={(id) => onOpenNote(id)} />
      <button type="button" onClick={() => fb.open(SESSION)}>
        open
      </button>
      <button type="button" onClick={() => fb.open(OTHER)}>
        other
      </button>
      <button type="button" onClick={() => void fb.send("next question")}>
        send
      </button>
    </>
  );
}

const blank: Omit<TranscriptMessage, "role" | "text"> = {
  reasoning: "",
  thinking: false,
  streaming: false,
  tools: [],
  views: [],
};

describe("a transcript turn", () => {
  beforeEach(() => {
    drawn.length = 0;
  });

  it("is not drawn again by the deltas of a later one", async () => {
    const stream = gated();
    const d = depsFor({ chat: () => stream.chat() });
    const { container } = render(<Harness d={d} onOpenNote={vi.fn()} />);
    await screen.findByText("open");
    fireEvent.click(screen.getByText("open"));
    await screen.findByText("the settled answer");
    expect(container.querySelector(".fb-streaming")).toBeNull();

    fireEvent.click(screen.getByText("send"));
    await act(async () => stream.push({ type: "text_delta", text: "word0 " }));
    await screen.findByText(/word0/);
    await waitFor(() => expect(container.querySelector(".fb-chat.fb-streaming")).not.toBeNull());

    drawn.length = 0;
    for (let i = 1; i <= 5; i++)
      await act(async () => stream.push({ type: "text_delta", text: `word${i} ` }));
    await screen.findByText(/word5/);
    // The live turn did draw, so an empty list below would not be a harness that sees nothing.
    expect(drawn.some((t) => t.includes("word5"))).toBe(true);
    expect(drawn.filter((t) => t === "the settled answer")).toEqual([]);

    await act(async () => {
      stream.push({ type: "done", stop_reason: "end_turn" } as ChatEvent);
      stream.push(null);
    });
    await waitFor(() => expect(container.querySelector(".fb-streaming")).toBeNull());
  });

  it("draws a chat whole before it skips any of it, when opened mid-stream", async () => {
    const stream = gated();
    const { container } = render(
      <Harness d={depsFor({ chat: () => stream.chat() })} onOpenNote={vi.fn()} />,
    );
    fireEvent.click(await screen.findByText("open"));
    await screen.findByText("the settled answer");
    fireEvent.click(screen.getByText("send"));
    await act(async () => stream.push({ type: "text_delta", text: "word0 " }));
    await waitFor(() => expect(container.querySelector(".fb-streaming")).not.toBeNull());
    fireEvent.click(screen.getByText("other"));
    await waitFor(() => expect(screen.queryByText(/word0/)).toBeNull());
    fireEvent.click(screen.getByText("open"));
    // The commit that brings the live chat back has never laid its older turns out.
    expect(screen.getByText(/word0/)).toBeInTheDocument();
    expect(container.querySelector(".fb-streaming")).toBeNull();
    await waitFor(() => expect(container.querySelector(".fb-streaming")).not.toBeNull());
    await act(async () => stream.push(null));
  });

  it("sends an approval's outcome to the chat it was tapped in, not the one open now", async () => {
    const asked: ChatRequest[] = [];
    const staged = {
      role: "assistant",
      content: "Staged it.",
      tools: [
        {
          id: "t1",
          name: "propose",
          ok: true,
          proposal: { proposal_id: "p1", kind: "correction" },
        },
      ],
    } as unknown as TranscriptTurn;
    const d = depsFor({
      chat: async function* (body: ChatRequest): AsyncGenerator<ChatEvent> {
        asked.push(body);
        yield { type: "text_delta", text: "Noted." };
      },
      getTranscript: vi.fn(async (id: string) =>
        id === "A" ? [turn("user", "fix it"), staged] : [turn("user", "elsewhere")],
      ),
    });
    render(<Harness d={d} onOpenNote={vi.fn()} />);
    fireEvent.click(await screen.findByText("open"));
    fireEvent.click(await screen.findByText("approve"));
    fireEvent.click(screen.getByText("other"));
    await screen.findByText("elsewhere");
    await act(async () => void (await finishEnact?.()));
    await waitFor(() => expect(asked).toHaveLength(1));
    expect(asked[0]).toMatchObject({ session_id: "A", proposal_outcome: true });
  });

  it("keeps skipping while a delta rebuilds every message, as a running helper's chat does", async () => {
    const stream = gated();
    let fb: FullBrain | null = null;
    function Capture({ d }: { d: FullBrainDeps }) {
      fb = useFullBrain("fullbrain", d);
      return null;
    }
    render(<Capture d={depsFor({ chat: () => stream.chat() })} />);
    await waitFor(() => expect(fb?.sessions).toHaveLength(2));
    const base = fb as unknown as FullBrain;
    const at = (n: number): FullBrain => ({
      ...base,
      active: SESSION,
      messages: [
        { ...blank, role: "user", text: "the brief" },
        { ...blank, role: "assistant", text: `word${n}`, streaming: true },
      ],
    });
    const { container, rerender } = render(<FullBrainSurface fb={at(0)} />);
    await waitFor(() => expect(container.querySelector(".fb-streaming")).not.toBeNull());
    for (let n = 1; n <= 4; n++) {
      rerender(<FullBrainSurface fb={at(n)} />);
      expect(container.querySelector(".fb-streaming")).not.toBeNull();
      await act(async () => void (await new Promise((r) => setTimeout(r, 40))));
      expect(container.querySelector(".fb-streaming")).not.toBeNull();
    }
  });
});
