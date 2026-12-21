// A streamed delta must cost the turn it lands in and nothing else: a settled turn that
// renders again per delta makes streaming slower with every turn a chat gains.

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FullBrainSurface } from "./FullBrainSurface";
import type { AgentSession, ChatEvent, TranscriptTurn } from "./types";
import { type FullBrainDeps, useFullBrain } from "./useFullBrain";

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

function Harness({ d, onOpenNote }: { d: FullBrainDeps; onOpenNote: (id: string) => void }) {
  const fb = useFullBrain("fullbrain", d);
  return (
    <>
      {/* The host's own closure is new on every render, as HomeScreen's is. */}
      <FullBrainSurface fb={fb} onOpenNote={(id) => onOpenNote(id)} />
      <button type="button" onClick={() => fb.open(SESSION)}>
        open
      </button>
      <button type="button" onClick={() => void fb.send("next question")}>
        send
      </button>
    </>
  );
}

describe("a transcript turn", () => {
  beforeEach(() => {
    drawn.length = 0;
  });

  it("is not drawn again by the deltas of a later one", async () => {
    const stream = gated();
    const d = {
      listSessions: vi.fn(async () => [SESSION]),
      createSession: vi.fn(async () => SESSION),
      chat: () => stream.chat(),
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
    } as unknown as FullBrainDeps;
    const { container } = render(<Harness d={d} onOpenNote={vi.fn()} />);
    await screen.findByText("open");
    fireEvent.click(screen.getByText("open"));
    await screen.findByText("the settled answer");
    expect(container.querySelector(".fb-streaming")).toBeNull();

    fireEvent.click(screen.getByText("send"));
    await act(async () => stream.push({ type: "text_delta", text: "word0 " }));
    await screen.findByText(/word0/);
    expect(container.querySelector(".fb-chat.fb-streaming")).not.toBeNull();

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
});
