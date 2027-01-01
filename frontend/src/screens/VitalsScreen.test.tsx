import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BoxEvent,
  CallAttribution,
  CallLiveFrame,
  CallSpeed,
  CallTrace,
  LiveTurn,
  LiveTurns,
  ModelCall,
  ModelCallGroup,
  ModelCalls,
  VitalsRangeHistory,
} from "../api/client";
import { perSecond } from "../hostVitals";
import {
  VitalsScreen,
  buildColumns,
  columnGrid,
  decodeColumns,
  formatChip,
  formatElapsed,
  prefillColumns,
  withFreshCalls,
} from "./VitalsScreen";

const opsTurns = vi.hoisted(() => vi.fn());
const history = vi.hoisted(() => ({
  samples: [] as { at: number; gpu: number | null }[],
}));

vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  api: {
    opsTurns,
    opsTurnDetail,
    opsVitalsHistory,
    opsVitalsEvents,
    opsVitalsCalls,
    opsVitalsCallsLive,
    opsVitalsTurn,
    chatResume,
    opsVitalsAttribution,
    opsVitalsRangeHistory,
    opsVitalsSpeed,
    opsVitalsCallTrace,
    opsReportClientVitals,
  },
}));
// Partial: the screen reads a driveable ring, while `perSecond` — pure bucketing the
// tests above exercise directly — stays real.
vi.mock("../hostVitals", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../hostVitals")>()),
  vitalsHistory: () => history.samples,
  seedVitalsHistory: seedSpy,
  vitalsDiagnostics: () => ({ frames: 0, sinceLastFrameMs: -1 }),
}));

const opsTurnDetail = vi.hoisted(() => vi.fn());
const opsVitalsHistory = vi.hoisted(() => vi.fn());
const opsVitalsEvents = vi.hoisted(() => vi.fn());
const noCalls = vi.hoisted(
  () => async (): Promise<ModelCalls> => ({ groups: [], activities: [], running: [], calls: [] }),
);
const opsVitalsAttribution = vi.hoisted(() =>
  vi.fn(
    async (_s: number, _b: number, _until?: number | null): Promise<CallAttribution | null> => null,
  ),
);
const opsVitalsRangeHistory = vi.hoisted(() =>
  vi.fn(
    async (_s: number, _n?: number, _until?: number | null): Promise<VitalsRangeHistory | null> =>
      null,
  ),
);
const opsVitalsSpeed = vi.hoisted(() =>
  vi.fn(async (_s: number): Promise<CallSpeed | null> => null),
);
const opsVitalsCallTrace = vi.hoisted(() =>
  vi.fn(async (_id: string): Promise<CallTrace> => {
    throw new Error("no trace");
  }),
);
const opsVitalsCalls = vi.hoisted(() => vi.fn(noCalls));
// The calls' live stream: quiet unless a test says what a call is writing, then open until
// the screen lets it go.
const liveWords = vi.hoisted(() => ({ frames: [] as CallLiveFrame[] }));
const opsVitalsCallsLive = vi.hoisted(() =>
  vi.fn(async function* (signal?: AbortSignal) {
    yield* liveWords.frames;
    await new Promise((resolve) => signal?.addEventListener("abort", resolve));
  }),
);
const opsVitalsTurn = vi.hoisted(() => vi.fn());
const chatResume = vi.hoisted(() => vi.fn());
const seedSpy = vi.hoisted(() => vi.fn());
const opsReportClientVitals = vi.hoisted(() => vi.fn(async () => {}));

function turn(over: Partial<LiveTurn> = {}): LiveTurn {
  return {
    id: "run_parent",
    kind: "agent",
    status: "running",
    name: "agent",
    started_at: "2026-08-16T07:41:56Z",
    ended_at: null,
    elapsed_ms: 252_000,
    step_count: 9,
    cost_tokens: 38_200,
    progress_note: "synthesizing 6 sources",
    parent_run_id: null,
    session_id: "sess_4b1e",
    domain_code: null,
    ran_as: "scoped",
    prompt_version: "fullbrain@v14",
    trigger_pipeline: null,
    call: {
      provider: "anthropic",
      model: "claude-opus-4-6",
      reasoning_effort: "high",
      context_window: 200_000,
      persona: "jerv",
      tools: ["notes.search", "web.fetch"],
      user_message: "Dig into heat pump sizing.",
    },
    ...over,
  };
}

function roster(turns: LiveTurn[], gpu: number | null = 40): LiveTurns {
  return { turns, gpu_busy_percent: gpu };
}

function event(over: Partial<BoxEvent> = {}): BoxEvent {
  return {
    at_ms: Date.now() - 12_000,
    ended_ms: null,
    kind: "model_load",
    subject: "gpt-oss-120b",
    detail: "",
    status: "running",
    source: "api",
    ...over,
  };
}

describe("VitalsScreen", () => {
  beforeEach(() => {
    history.samples = [];
    opsTurns.mockReset().mockResolvedValue(roster([turn()]));
    opsTurnDetail.mockReset().mockResolvedValue({ steps: [], output: null, prompt: null });
    opsVitalsHistory.mockReset().mockResolvedValue([]);
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    seedSpy.mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it("lists what is running with its progress", async () => {
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("synthesizing 6 sources")).toBeInTheDocument();
    expect(screen.getByText("Agent runs, running")).toBeInTheDocument();
  });

  it("nests a fan's children under the turn that spawned them", async () => {
    opsTurns.mockResolvedValue(
      roster([
        turn(),
        turn({ id: "kid_a", kind: "subagent", name: "spec sweep", parent_run_id: "run_parent" }),
      ]),
    );
    const { container } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await screen.findByText("spec sweep");

    expect(container.querySelectorAll(".vitals-row.child")).toHaveLength(1);
  });

  it("opens a turn's detail level when its row is tapped", async () => {
    const onSelect = vi.fn();
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={onSelect} />);
    await screen.findByText("synthesizing 6 sources");

    fireEvent.click(screen.getByRole("button", { name: /synthesizing 6 sources/ }));

    expect(onSelect).toHaveBeenCalledWith("run_parent");
  });

  it("shows the call a turn was set up with", async () => {
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/claude-opus-4-6 · anthropic/)).toBeInTheDocument();
    expect(screen.getByText("200,000 tokens")).toBeInTheDocument();
    expect(screen.getByText("Dig into heat pump sizing.")).toBeInTheDocument();
  });

  it("says a turn's prompt was not recorded rather than leaving a blank", async () => {
    // Prompts live in the server's memory for the life of the process, so a run from
    // before a restart genuinely has none — the screen explains that.
    opsTurnDetail.mockResolvedValue({ steps: [], output: null, prompt: null });
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/Not recorded for this turn/)).toBeInTheDocument();
  });

  it("draws no agent-run list on a quiet run log", async () => {
    // The old empty state said "No agent turns" under running model calls. The calls list
    // answers what the GPU is doing now; an empty run log has nothing to add.
    opsTurns.mockResolvedValue(roster([], 94));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("94%")).toBeInTheDocument();
    expect(screen.queryByText(/No agent turns/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Agent runs/)).not.toBeInTheDocument();
  });

  it("renders a run that carries no call stamp", async () => {
    opsTurns.mockResolvedValue(
      roster([turn({ call: null, kind: "pipeline", trigger_pipeline: "nightly-reconcile" })]),
    );
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/before its call was recorded/)).toBeInTheDocument();
    expect(screen.getByText("nightly-reconcile")).toBeInTheDocument();
  });

  it("distinguishes a wildcard toolset from an empty one", async () => {
    // null is the registry wildcard ("every in-scope tool"); [] is genuinely none.
    // Rendering both the same would tell the owner a jerv turn holds no tools.
    opsTurns.mockResolvedValue(roster([turn({ call: { tools: null } })]));
    const wildcard = render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);
    expect(await screen.findByText("every in-scope tool")).toBeInTheDocument();
    wildcard.unmount();

    opsTurns.mockResolvedValue(roster([turn({ call: { tools: [] } })]));
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("none")).toBeInTheDocument();
  });

  it("shows the step trail and the streaming raw output", async () => {
    opsTurnDetail.mockResolvedValue({
      steps: [
        {
          idx: 0,
          kind: "notes.search",
          name: '"heat pump" · 11 hits',
          ok: true,
          cost_tokens: 400,
          error: null,
        },
        {
          idx: 1,
          kind: "web.fetch",
          name: "acca.org/manual-j",
          ok: null,
          cost_tokens: 0,
          error: null,
        },
      ],
      output: {
        live: true,
        answer: "Short version: the heuristic is oversizing you.",
        reasoning: "Two sources disagree on the sizing rule.",
        steps: [],
      },
    });
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("acca.org/manual-j")).toBeInTheDocument();
    // A step still in flight reads as live, not as failed.
    expect(screen.getByText("live")).toBeInTheDocument();
    expect(screen.getByText("streaming")).toBeInTheDocument();
    expect(screen.getByText(/the heuristic is oversizing you/)).toBeInTheDocument();
    expect(screen.getByText(/Two sources disagree/)).toBeInTheDocument();
  });

  it("says a turn has produced nothing yet rather than showing a blank box", async () => {
    opsTurnDetail.mockResolvedValue({ steps: [], output: null });
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/no live handle/)).toBeInTheDocument();
  });

  it("marks output read from the transcript rather than implying it is live", async () => {
    // A sub-agent has no live handle, so its output comes from the stored transcript.
    // Labeling that as streaming would be a lie.
    opsTurnDetail.mockResolvedValue({
      steps: [],
      output: { live: false, answer: "MXZ-SM36: rated 36,000 BTU.", reasoning: "", steps: [] },
    });
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/Read from the stored transcript/)).toBeInTheDocument();
    expect(screen.queryByText("streaming")).toBeNull();
  });

  it("stops polling a settled turn's output", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    opsTurns.mockResolvedValue(roster([turn({ status: "error" })]));
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsTurnDetail).toHaveBeenCalled());
    const calls = opsTurnDetail.mock.calls.length;

    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });

    // A settled turn's output cannot change, so one fetch is the whole job.
    expect(opsTurnDetail.mock.calls.length).toBe(calls);
  });

  it("seeds the graph from the server's recorded history", async () => {
    // Without this the plot starts empty after a reload — you could not open the screen
    // to look at the spike you had just felt.
    opsVitalsHistory.mockResolvedValue([{ at_ms: 1_000_000, gpu: 61 }]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await waitFor(() => expect(seedSpy).toHaveBeenCalledWith([{ at_ms: 1_000_000, gpu: 61 }]));
  });

  it("re-reads the box's record so a reconnect is not a hole in the trace", async () => {
    // The live stream is the graph's source, and nothing in the browser records the
    // seconds it is down for. The box recorded them; the merge only fills seconds this
    // session lacks, so re-reading a short window patches the gap instead of leaving it.
    vi.useFakeTimers();
    opsVitalsHistory.mockResolvedValue([]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(opsVitalsHistory).toHaveBeenCalledWith(3600); // the whole ring, on arrival

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });

    // …and only the recent past on the timer: it is patching a reconnect, not reloading
    // an hour of history every half minute.
    expect(opsVitalsHistory).toHaveBeenLastCalledWith(120);
    vi.useRealTimers();
  });

  it("survives having no recorded history", async () => {
    opsVitalsHistory.mockRejectedValue(new Error("nope"));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    // The graph still fills from the live stream; a missing past is not an error state.
    expect(await screen.findByText("Agent runs, running")).toBeInTheDocument();
  });

  it("shows the prompt the model actually received, behind a toggle", async () => {
    opsTurnDetail.mockResolvedValue({
      steps: [],
      output: null,
      prompt: {
        system: "You are jerv.",
        messages: [{ role: "user", content: "size the heat pump" }],
        tools: ["web.fetch"],
        round_index: 3,
        truncated: false,
        system_chars: 4200,
        message_chars: 18_400,
      },
    });
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    // Collapsed by default — it is the largest thing on the screen.
    const toggle = await screen.findByRole("button", { name: /Show the .* actually sent/ });
    expect(screen.queryByText("You are jerv.")).toBeNull();

    fireEvent.click(toggle);

    expect(screen.getByText(/You are jerv./)).toBeInTheDocument();
    expect(screen.getByText(/size the heat pump/)).toBeInTheDocument();
    expect(screen.getByText("round 3")).toBeInTheDocument();
  });

  it("says a clipped prompt was clipped rather than showing it as short", async () => {
    opsTurnDetail.mockResolvedValue({
      steps: [],
      output: null,
      prompt: {
        system: "s",
        messages: [{ role: "user", content: "x" }],
        tools: [],
        round_index: 1,
        truncated: true,
        system_chars: 4000,
        message_chars: 500_000,
      },
    });
    render(<VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: /Show the .* actually sent/ }));

    // The size reported is the REAL one, not the clipped length.
    expect(screen.getByText(/Clipped for display/)).toHaveTextContent("504k chars");
  });

  it("does not let a settled turn's stale response land under another turn", async () => {
    // Tapping a child row changes runId WITHOUT unmounting. The settled-turn path used
    // to return before setting `cancelled`, so the previous turn's in-flight fetch
    // could resolve last and render its output under the new turn's header.
    let resolveFirst: (v: unknown) => void = () => {};
    opsTurnDetail.mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolveFirst = res;
        }),
    );
    // The roster must hold BOTH, or `selected` is null and no detail renders at all.
    opsTurns.mockResolvedValue(
      roster([turn({ status: "done" }), turn({ id: "kid", status: "done" })]),
    );
    const { rerender, container } = render(
      <VitalsScreen selectedTurnId="run_parent" onSelectTurn={vi.fn()} />,
    );
    await waitFor(() => expect(opsTurnDetail).toHaveBeenCalledWith("run_parent"));

    opsTurnDetail.mockResolvedValue({
      steps: [],
      output: { live: false, answer: "the CHILD's answer", reasoning: "", steps: [] },
      prompt: null,
    });
    rerender(<VitalsScreen selectedTurnId="kid" onSelectTurn={vi.fn()} />);
    await waitFor(() =>
      expect(container.querySelector(".vitals-raw pre")?.textContent).toContain("CHILD"),
    );

    // The first turn's response arrives late — it must not replace what is on screen.
    resolveFirst({
      steps: [],
      output: { live: false, answer: "the PARENT's answer", reasoning: "", steps: [] },
      prompt: null,
    });
    await act(async () => {});

    const shown = container.querySelector(".vitals-raw pre")?.textContent ?? "";
    expect(shown).not.toContain("PARENT");
    expect(shown).toContain("CHILD");
  });

  it("stops polling the roster when unmounted", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { unmount } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsTurns).toHaveBeenCalled());
    const calls = opsTurns.mock.calls.length;

    unmount();
    await act(async () => {
      vi.advanceTimersByTime(12_000);
    });

    expect(opsTurns.mock.calls.length).toBe(calls);
  });
});

describe("perSecond", () => {
  const at = (secondsAgo: number, gpu: number | null) => ({
    at: NOW_MS - secondsAgo * 1000,
    gpu,
  });
  const NOW_MS = 1_760_000_000_000;

  it("gives every second its own slot, at full resolution", () => {
    const slots = perSecond([at(2, 10), at(1, 20), at(0, 30)], 3, (s) => s.gpu, NOW_MS);

    expect(slots).toEqual([10, 20, 30]);
  });

  it("keeps a sample in the same slot as the window scrolls", () => {
    // The bucketer this replaced derived its edges from Date.now() on every tick, so the
    // partition slid and samples visibly hopped columns while the data sat still.
    const sample = at(5, 42);
    const first = perSecond([sample], 10, (s) => s.gpu, NOW_MS);
    const later = perSecond([sample], 10, (s) => s.gpu, NOW_MS + 3000);

    expect(first.indexOf(42)).toBe(4);
    expect(later.indexOf(42)).toBe(1); // moved left by exactly the 3s that elapsed
  });

  it("leaves a second with no reading null rather than zero", () => {
    const slots = perSecond([at(2, 10), at(0, 30)], 3, (s) => s.gpu, NOW_MS);

    expect(slots).toEqual([10, null, 30]);
  });

  it("drops samples outside the window", () => {
    expect(perSecond([at(600, 88)], 60, (s) => s.gpu, NOW_MS).every((v) => v === null)).toBe(true);
  });

  it("keeps the higher of two readings landing in one second", () => {
    // Both land in the second BEFORE `now` (NOW_MS is a whole second), so the window has
    // to be wide enough to include it.
    const slots = perSecond(
      [
        { at: NOW_MS - 400, gpu: 12 },
        { at: NOW_MS - 200, gpu: 97 },
      ],
      2,
      (s) => s.gpu,
      NOW_MS,
    );

    expect(slots).toEqual([97, null]);
  });
});

describe("what the box was doing", () => {
  beforeEach(() => {
    history.samples = [];
    opsTurns.mockReset().mockResolvedValue(roster([]));
    opsTurnDetail.mockReset().mockResolvedValue({ steps: [], output: null, prompt: null });
    opsVitalsHistory.mockReset().mockResolvedValue([]);
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    seedSpy.mockReset();
  });

  it("says what is loading while it is still loading", async () => {
    // The line the whole surface exists for: the GPU is pinned, nothing is in the roster,
    // and the reason is a model reading tens of GB into memory RIGHT NOW.
    opsVitalsEvents.mockResolvedValue([event()]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("loading gpt-oss-120b…")).toBeInTheDocument();
  });

  it("names what a prefill is reading, not just that it is reading", async () => {
    // A turn deep in a tool loop resends a prompt the KV cache already holds; the only new
    // thing in front of the model is the result that just came back. "reading the prompt…"
    // for a 33 s wait on a fetched page names the wrong thing, which is what the owner
    // reported — the box knows the right one and puts it on the row.
    opsVitalsEvents.mockResolvedValue([
      event({ kind: "prefill", detail: "what web_fetch returned", percent: 0.45 }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("reading what web_fetch returned…")).toBeInTheDocument();
    // And only once: the phrase is the label's subject, so a meta column repeating it would
    // say the same thing twice on one row.
    expect(screen.queryByText("what web_fetch returned")).not.toBeInTheDocument();
  });

  it("keeps the old words for a row from a box that named nothing", async () => {
    opsVitalsEvents.mockResolvedValue([
      event({ kind: "prefill", ended_ms: Date.now() - 1000, status: "ok" }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("read the prompt")).toBeInTheDocument();
  });

  it("says how far in a running load is, where a long name cannot clip it", async () => {
    // The elapsed count beside the row answers "how long has this been going". Only the
    // fraction answers "how much longer" — which on a load that reads tens of GB is the
    // question actually being asked while the trace above it sits pinned.
    //
    // OUTSIDE the label on purpose. It used to be appended to it, and the label truncates
    // with an ellipsis — so on a phone the percentage was the part that got cut off, which
    // is what the owner reported seeing (a row reading "loading gpt-oss-120b…" with the
    // figure clipped) while the box's own record held 12%.
    opsVitalsEvents.mockResolvedValue([event({ percent: 0.43 })]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("loading gpt-oss-120b…")).toBeInTheDocument();
    expect(screen.getByText("43%")).toBeInTheDocument();
  });

  it("shows a load with no parseable fraction without inventing one", async () => {
    // A gateway build that prints no progress line is the ordinary case, and "0%" on a
    // load that is halfway through reads as stuck.
    opsVitalsEvents.mockResolvedValue([event({ percent: null })]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("loading gpt-oss-120b…")).toBeInTheDocument();
  });

  it("puts no fraction on a load that has finished", async () => {
    // "loaded gpt-oss-120b 100%" would put a progress figure on a row whose whole point is
    // that there is no more progress to make.
    opsVitalsEvents.mockResolvedValue([
      event({ status: "ok", ended_ms: Date.now() - 2_000, percent: 1 }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("loaded gpt-oss-120b")).toBeInTheDocument();
  });

  it("says why a model was evicted, not just that it was", async () => {
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "model_unload",
        subject: "qwen35",
        detail: "to make room for gpt-oss-120b",
        status: "ok",
        ended_ms: Date.now() - 11_000,
      }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("unloaded qwen35")).toBeInTheDocument();
    expect(screen.getByText("to make room for gpt-oss-120b")).toBeInTheDocument();
  });

  it("says when the memory ledger disagreed with the gate that let a load through", async () => {
    // The reservation ledger runs in shadow: it records what it WOULD have refused and
    // refuses nothing. That verdict is the entire evidence base for whether it is ever allowed
    // to decide — and the owner runs this box remotely with no terminal, so a verdict that
    // only exists in a container log is one nobody can act on.
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "ledger_shadow_refusal",
        subject: "qwen3-coder-next",
        detail: "qwen3-coder-next needs 59.6 GB of host memory and there is 47.0 GB free",
        status: "failed",
        ended_ms: Date.now() - 5_000,
      }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(
      await screen.findByText("the memory ledger would have refused qwen3-coder-next"),
    ).toBeInTheDocument();
    // The arithmetic has to come with it, or it is a refusal the owner cannot act on.
    expect(
      screen.getByText("qwen3-coder-next needs 59.6 GB of host memory and there is 47.0 GB free"),
    ).toBeInTheDocument();
  });

  it("names an ENFORCED ledger refusal as an action, not a question", async () => {
    // The shadow kind's authoritative twin. Out of shadow, a refusal costs the owner a load,
    // so it must not read softer than what it did — and it must still carry the arithmetic.
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "ledger_refusal",
        subject: "qwen3-coder-next",
        detail: "qwen3-coder-next needs 59.6 GB of host memory and there is 47.0 GB free",
        status: "failed",
        ended_ms: Date.now() - 5_000,
      }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(
      await screen.findByText("the memory ledger refused qwen3-coder-next"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("qwen3-coder-next needs 59.6 GB of host memory and there is 47.0 GB free"),
    ).toBeInTheDocument();
  });

  it("labels the prompt-cache disk save and restore in the owner's language", async () => {
    // kv_prefix events explain latency the owner would otherwise puzzle over: a restore row
    // is WHY a turn was fast after a boot; its detail carries the numbers.
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "kv_prefix_restored",
        subject: "gpt-oss-120b",
        detail: "28757-token jerv prefix restored from disk in 1840 ms",
        status: "ok",
        ended_ms: Date.now() - 5_000,
      }),
      event({
        kind: "kv_prefix_saved",
        subject: "gpt-oss-120b",
        detail: "28757-token jerv prefix saved to disk",
        status: "ok",
        ended_ms: Date.now() - 9_000,
      }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(
      await screen.findByText("restored gpt-oss-120b's prompt cache from disk"),
    ).toBeInTheDocument();
    expect(screen.getByText("saved gpt-oss-120b's prompt cache to disk")).toBeInTheDocument();
    expect(
      screen.getByText("28757-token jerv prefix restored from disk in 1840 ms"),
    ).toBeInTheDocument();
  });

  it("says when a background job was given up on because its model cannot fit", async () => {
    // The subject is the JOB KIND: a directly-enqueued job has no run step, so this row is
    // the only trace of the failure the owner has, and the detail is its payload.
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "job_refused_no_room",
        subject: "ocr_attachment",
        detail: "gpt-oss-120b needs 200.0 GB of host memory and this box has 118.0 GB to give",
        status: "failed",
        ended_ms: Date.now() - 5_000,
      }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(
      await screen.findByText("gave up on the ocr attachment job — its model cannot fit"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "gpt-oss-120b needs 200.0 GB of host memory and this box has 118.0 GB to give",
      ),
    ).toBeInTheDocument();
  });

  it("marks work the background half of the box started", async () => {
    // A load nothing on screen asked for is the confusing one — say where it came from.
    opsVitalsEvents.mockResolvedValue([event({ source: "worker" })]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("background")).toBeInTheDocument();
  });

  it("puts a load still in flight above the history", async () => {
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "model_unload",
        subject: "qwen35",
        status: "ok",
        at_ms: Date.now() - 2_000,
        ended_ms: Date.now() - 1_000,
      }),
      event({ at_ms: Date.now() - 30_000 }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await screen.findByText("loading gpt-oss-120b…");
    const rows = screen.getAllByText(/loading gpt-oss-120b…|unloaded qwen35/);
    expect(rows[0]).toHaveTextContent("loading gpt-oss-120b…");
  });

  it("does not claim a render finished when its process died under it", async () => {
    // The api restarted mid-render, so the row was never settled. Saying "rendered an
    // image" would claim a success nobody observed.
    opsVitalsEvents.mockResolvedValue([
      event({ kind: "image_render", subject: "qwen-image", status: "stale" }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("qwen-image — render stopped reporting")).toBeInTheDocument();
    expect(screen.queryByText(/rendered an image/)).not.toBeInTheDocument();
  });

  it("names a music render as a track, not an image", async () => {
    opsVitalsEvents.mockResolvedValue([
      event({
        kind: "image_render",
        subject: "ace-step-1.5-turbo",
        status: "ok",
        at_ms: Date.now() - 60_000,
        ended_ms: Date.now() - 1_000,
      }),
      event({ kind: "image_render", subject: "ace-step-1.5-xl-turbo", status: "running" }),
      event({
        kind: "image_render",
        subject: "ace-step-1.5-turbo",
        status: "failed",
        at_ms: Date.now() - 90_000,
        ended_ms: Date.now() - 80_000,
      }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("composed a track (ace-step-1.5-turbo)")).toBeInTheDocument();
    expect(screen.getByText("composing a track (ace-step-1.5-xl-turbo)…")).toBeInTheDocument();
    expect(screen.getByText("track failed (ace-step-1.5-turbo)")).toBeInTheDocument();
    expect(screen.queryByText(/an image/)).not.toBeInTheDocument();
  });

  it("does not draw an empty card on a quiet box", async () => {
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsVitalsEvents).toHaveBeenCalled());

    expect(screen.queryByText(/On the box, last/)).not.toBeInTheDocument();
  });

  it("answers for the moment, not the week, on a long range", async () => {
    opsVitalsEvents.mockResolvedValue([event({ status: "ok", ended_ms: Date.now() - 2000 })]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsVitalsEvents).toHaveBeenCalledWith(900));

    fireEvent.click(screen.getByRole("button", { name: "7d" }));

    // Loads and renders are the moment's detail; a week of them is not what this list is for.
    expect(await screen.findByText(/On the box, last 15m/)).toBeInTheDocument();
    expect(opsVitalsEvents).not.toHaveBeenCalledWith(7 * 86_400);
  });

  it("survives the box having nothing to say about itself", async () => {
    // An explanation that breaks the screen it is explaining is worse than no explanation.
    opsVitalsEvents.mockRejectedValue(new Error("nope"));
    opsTurns.mockResolvedValue(roster([turn()]));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("synthesizing 6 sources")).toBeInTheDocument();
  });
});

describe("the roster over a window", () => {
  beforeEach(() => {
    opsTurnDetail.mockResolvedValue({ steps: [], output: null, prompt: null });
    opsVitalsHistory.mockResolvedValue([]);
    opsVitalsEvents.mockReset().mockResolvedValue([]);
  });

  it("asks the server for the window the graph is showing, up to 15 minutes", async () => {
    opsTurns.mockResolvedValue(roster([]));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsTurns).toHaveBeenCalledWith(900));

    fireEvent.click(screen.getByRole("button", { name: "24h" }));

    // The run log is the detail behind a turn: a day of it is not what this list is for.
    expect(screen.getByRole("button", { name: "24h" })).toHaveAttribute("aria-pressed", "true");
    expect(opsTurns).not.toHaveBeenCalledWith(86_400);
  });

  it("separates turns that are running from turns that merely ran", async () => {
    opsTurns.mockResolvedValue(
      roster([
        turn({ id: "run_live", name: "live one" }),
        turn({
          id: "run_done",
          name: "done one",
          status: "ok",
          ended_at: "2026-08-16T07:45:00Z",
          parent_run_id: null,
        }),
      ]),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("Agent runs, running")).toBeInTheDocument();
    expect(screen.getByText("Agent runs, last 15m")).toBeInTheDocument();
  });

  it("does not age a turn that has already finished", async () => {
    // Its elapsed time stopped when it did; ticking it would have every settled turn in
    // a 15-minute window appear to still be going.
    vi.useFakeTimers();
    try {
      opsTurns.mockResolvedValue(
        roster([
          turn({
            id: "run_done",
            status: "ok",
            ended_at: "2026-08-16T07:45:00Z",
            elapsed_ms: 42_000,
          }),
        ]),
      );
      render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
      await vi.advanceTimersByTimeAsync(0);
      expect(screen.getByText("42s")).toBeInTheDocument();

      await vi.advanceTimersByTimeAsync(5000);

      expect(screen.getByText("42s")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("a payload that omits ended_at", () => {
  it("reads as still running, not as finished", async () => {
    // `undefined === null` is false, so a strict check dropped every turn from a payload
    // without the field into the settled group and badged live work as done.
    opsTurnDetail.mockResolvedValue({ steps: [], output: null, prompt: null });
    opsVitalsHistory.mockResolvedValue([]);
    const { ended_at: _omitted, ...withoutField } = turn();
    opsTurns.mockResolvedValue(roster([withoutField as LiveTurn]));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("Agent runs, running")).toBeInTheDocument();
    expect(screen.queryByText(/^Agent runs, last/)).not.toBeInTheDocument();
  });
});

describe("formatElapsed", () => {
  it("reads in the unit that fits", () => {
    expect(formatElapsed(42_000)).toBe("42s");
    expect(formatElapsed(252_000)).toBe("4m 12s");
    expect(formatElapsed(7_500_000)).toBe("2h 05m");
  });
});

describe("stream health", () => {
  it("says the meter is blind when no frame has ever arrived", async () => {
    // The failure this exists for: the top bar blank while the box serves 97% happily. A
    // connection the browser declines to open leaves no server-side trace, so the browser
    // has to be the one that says so.
    opsTurns.mockResolvedValue(roster([]));
    opsVitalsHistory.mockResolvedValue([]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("no frames")).toBeInTheDocument();
  });

  it("reports what the browser saw back to the box", async () => {
    // So it can be read through the debug token rather than needing someone to be holding
    // the phone when it happens.
    opsTurns.mockResolvedValue(roster([]));
    opsVitalsHistory.mockResolvedValue([]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await waitFor(() => expect(opsReportClientVitals).toHaveBeenCalled());
  });
});

describe("a list under load", () => {
  beforeEach(() => {
    history.samples = [];
    opsTurns.mockReset().mockResolvedValue(roster([]));
    opsTurnDetail.mockReset().mockResolvedValue({ steps: [], output: null, prompt: null });
    opsVitalsHistory.mockReset().mockResolvedValue([]);
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    seedSpy.mockReset();
  });

  // Option J from the GUI gate: a section shows four rows and offers the rest, so the
  // screen's length tracks what the owner asked for rather than how busy the box is. The
  // report this came from had ten model loads standing between the graph and the roster.
  it("caps the box-events list and hands over the rest on demand", async () => {
    opsTurns.mockResolvedValue(roster([]));
    opsVitalsEvents.mockResolvedValue(
      Array.from({ length: 10 }, (_, i) =>
        event({ subject: `model-${i}`, at_ms: Date.now() - i * 1000, ended_ms: Date.now() }),
      ),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    const more = await screen.findByRole("button", { name: /Show all 10/ });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("6 more")).toBeInTheDocument();
    expect(screen.getByText("loaded model-3")).toBeInTheDocument();
    expect(screen.queryByText("loaded model-4")).not.toBeInTheDocument();

    fireEvent.click(more);

    expect(await screen.findByText("loaded model-9")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Show fewer/ }));
    expect(screen.queryByText("loaded model-4")).not.toBeInTheDocument();
  });

  it("leaves a list that fits alone", async () => {
    opsTurns.mockResolvedValue(roster([]));
    opsVitalsEvents.mockResolvedValue(
      Array.from({ length: 4 }, (_, i) =>
        event({ subject: `model-${i}`, at_ms: Date.now() - i * 1000, ended_ms: Date.now() }),
      ),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("loaded model-3")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show all/ })).not.toBeInTheDocument();
  });

  it("never hides a load that is still running behind the cap", async () => {
    // The row the screen was opened for. It sorts first, so the cap can only ever take
    // from the settled tail — this is the guard on that ordering.
    opsTurns.mockResolvedValue(roster([]));
    opsVitalsEvents.mockResolvedValue([
      ...Array.from({ length: 9 }, (_, i) =>
        event({ subject: `old-${i}`, at_ms: Date.now() - i * 1000, ended_ms: Date.now() }),
      ),
      event({ subject: "right-now", at_ms: Date.now() - 30_000, ended_ms: null }),
    ]);
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/loading right-now/)).toBeInTheDocument();
  });

  it("caps the roster too, counting a fan's children as rows of their own", async () => {
    opsTurns.mockResolvedValue(
      roster(
        Array.from({ length: 6 }, (_, i) =>
          turn({ id: `run_${i}`, name: `turn ${i}`, ended_at: null }),
        ),
      ),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("turn 3")).toBeInTheDocument();
    expect(screen.queryByText("turn 4")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Show all 6/ }));
    expect(screen.getByText("turn 5")).toBeInTheDocument();
  });

  it("keeps a parent and its fan together rather than cutting the fan in half", async () => {
    // A group whose first parent brought a wide fan shows all of it: half a fan reads as a
    // fan that lost children, not as a list that was trimmed.
    opsTurns.mockResolvedValue(
      roster([
        turn({ id: "run_parent", name: "research", ended_at: null }),
        ...Array.from({ length: 5 }, (_, i) =>
          turn({
            id: `kid_${i}`,
            kind: "subagent",
            name: `sweep ${i}`,
            parent_run_id: "run_parent",
            ended_at: null,
          }),
        ),
      ]),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("research")).toBeInTheDocument();
    expect(screen.getByText("sweep 4")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show all/ })).not.toBeInTheDocument();
  });
});

function group(over: Partial<ModelCallGroup> = {}): ModelCallGroup {
  return {
    activity: "games",
    kind: "Creature",
    subject: "",
    ref: "persona:1",
    caller: "creature",
    who: "Dave",
    label: "think",
    model: "qwen3-vl-30b",
    via: "",
    preview: "",
    card: "",
    turn: "",
    local: true,
    calls: 214,
    running: 0,
    failed: 0,
    busy_ms: 580_000,
    input_tokens: 400_000,
    cached_tokens: 380_000,
    output_tokens: 18_000,
    prefill_tps: 380,
    decode_tps: 44,
    last_ms: Date.now() - 3000,
    ...over,
  };
}

let callSeq = 0;

function call(over: Partial<ModelCall> = {}): ModelCall {
  callSeq += 1;
  return {
    id: `call-${callSeq}`,
    started_ms: Date.now() - 2000,
    ended_ms: null,
    caller: "creature",
    who: "Dave",
    label: "think",
    task: "",
    model: "qwen3-vl-30b",
    local: true,
    status: "running",
    error: "",
    source: "api",
    activity: "games",
    kind: "Creature",
    subject: "",
    ref: "persona:1",
    purpose: "Choosing its next move",
    via: "",
    preview: "",
    card: "",
    turn: "",
    input_tokens: null,
    cached_tokens: null,
    output_tokens: null,
    live_tokens: null,
    live_text: null,
    first_token_ms: null,
    prefill_tps: null,
    decode_tps: null,
    timed_by_engine: false,
    ...over,
  };
}

function calls(over: Partial<ModelCalls> = {}): ModelCalls {
  return { groups: [], activities: [], running: [], calls: [], ...over };
}

const gm = (): ModelCall =>
  call({
    started_ms: Date.now() - 413_000,
    caller: "assistant",
    who: "",
    label: "assistant turn",
    task: "agent.turn",
    kind: "Campaign GM",
    subject: "The Sunken Keep",
    ref: "campaign:7",
    purpose: "Narrating turn 14 of The Sunken Keep",
    input_tokens: 38_204,
    cached_tokens: 35_100,
    live_tokens: 1212,
    first_token_ms: Date.now() - 320_000,
    prefill_tps: 410,
    decode_tps: 31,
  });

describe("every model call", () => {
  beforeEach(() => {
    history.samples = [];
    opsTurns.mockReset().mockResolvedValue(roster([], 98));
    opsTurnDetail.mockReset().mockResolvedValue({ steps: [], output: null, prompt: null });
    opsVitalsHistory.mockReset().mockResolvedValue([]);
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    opsVitalsCalls.mockReset().mockImplementation(noCalls);
    liveWords.frames = [];
    opsVitalsAttribution.mockReset().mockResolvedValue(null);
    opsVitalsRangeHistory.mockReset().mockResolvedValue(null);
    opsVitalsSpeed.mockReset().mockResolvedValue(null);
    seedSpy.mockReset();
  });

  it("says what a running call is, where it came from, why, and how fast", async () => {
    // The report this came from: "assistant turn" with no run row, under "No agent turns".
    opsVitalsCalls.mockResolvedValue(calls({ groups: [group({ running: 1 })], running: [gm()] }));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("Campaign GM")).toBeInTheDocument();
    expect(screen.getByText("The Sunken Keep")).toBeInTheDocument();
    expect(screen.getByText("Narrating turn 14 of The Sunken Keep")).toBeInTheDocument();
    expect(screen.getByText("prefill 410 t/s")).toBeInTheDocument();
    expect(screen.getByText("decode 31 t/s")).toBeInTheDocument();
    expect(screen.getByText(/92% cached/)).toBeInTheDocument();
    expect(screen.queryByText("assistant turn")).not.toBeInTheDocument();
  });

  it("says a call came through the debug token and shows a line of what it is writing", async () => {
    // The report: two bare "assistant turn" cards the owner had to ask about (2026-12-17).
    const debug = gm();
    Object.assign(debug, {
      kind: "",
      subject: "",
      purpose: "",
      via: "debug token",
    });
    liveWords.frames = [
      {
        type: "delta",
        call: debug.id,
        turn: "",
        offset: 0,
        text: "Let me check\nthe gateway logs",
      },
    ];
    opsVitalsCalls.mockResolvedValue(
      calls({ groups: [group({ running: 1, via: "debug token" })], running: [debug] }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect((await screen.findAllByText("debug token")).length).toBeGreaterThan(0);
    expect(screen.getByText("Let me check the gateway logs")).toBeInTheDocument();
  });

  it("shows the first lines of what a turn was asked on its card and its calls", async () => {
    // The owner, 2026-12-22: bare "assistant turn" cards said nothing of what each was about.
    const asked = "What's the weather in Port St. John?\nAnd tomorrow?";
    const bare = { kind: "", subject: "", caller: "assistant", who: "", label: "assistant turn" };
    const settled = call({ ...bare, status: "ok", ended_ms: Date.now(), preview: asked });
    opsVitalsCalls.mockResolvedValue(
      calls({ groups: [group({ ...bare, preview: asked })], calls: [settled] }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    const card = await screen.findByText(/Port St\. John/);
    expect(card).toHaveClass("vc-preview");
    expect(card.textContent).toBe(asked);
    fireEvent.click(screen.getByRole("button", { name: /assistant turn/ }));
    expect(await screen.findAllByText(/Port St\. John/)).toHaveLength(2);
  });

  it("lists a render with its prompt, size and model, and opens it to the whole prompt", async () => {
    // The owner, 2027-01-01: "image calls show up … their prompt and where they're going,
    // what model they're using".
    const prompt = "a fox in snow\nwatercolor\nsoft morning light";
    const painting = call({
      caller: "render",
      who: "",
      label: "image render",
      kind: "image render",
      model: "flux2-klein-9b",
      activity: "images",
      subject: "Winter cards",
      ref: "chat:1",
      purpose: "jerv painting a picture",
      preview: "a fox in snow\nwatercolor",
      prompt,
      detail: "1024×1024, 4 steps",
    });
    opsVitalsCalls.mockResolvedValue(calls({ running: [painting] }));
    const { unmount } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("image render")).toBeInTheDocument();
    expect(screen.getByText("Winter cards")).toBeInTheDocument();
    expect(screen.getByText("jerv painting a picture")).toBeInTheDocument();
    expect(screen.getByText("rendering…")).toBeInTheDocument();
    expect(screen.getByText("1024×1024, 4 steps")).toBeInTheDocument();
    expect(screen.queryByText("reading the prompt…")).not.toBeInTheDocument();
    unmount();

    render(<VitalsScreen selectedTurnId={`call:${painting.id}`} onSelectTurn={vi.fn()} />);
    const whole = await screen.findByText(/soft morning light/);
    expect(whole).toHaveClass("vc-prompt");
    expect(whole.textContent).toBe(prompt);
    expect(screen.queryByText("Where the time went")).not.toBeInTheDocument();
  });

  it("lists a Qwen3 voice speaking by its length and voice, never its words", async () => {
    const speaking = call({
      caller: "speech",
      who: "",
      label: "Qwen3 speech",
      kind: "Qwen3 speech",
      model: "qwen3-tts",
      activity: "chat",
      purpose: "",
      detail: "412 characters · ryan",
    });
    opsVitalsCalls.mockResolvedValue(calls({ running: [speaking] }));
    const { unmount } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    expect(await screen.findByText("Qwen3 speech")).toBeInTheDocument();
    expect(screen.getByText("speaking…")).toBeInTheDocument();
    expect(screen.getByText("412 characters · ryan")).toBeInTheDocument();
    unmount();

    render(<VitalsScreen selectedTurnId={`call:${speaking.id}`} onSelectTurn={vi.fn()} />);
    expect(await screen.findByText(/The words are not kept/)).toBeInTheDocument();
    expect(screen.queryByText("Where the time went")).not.toBeInTheDocument();
  });

  it("shows a running call's own page the last four lines of its reply, breaks kept", async () => {
    // The owner, 2026-12-18: the list's one line tells what is active; the call's page is
    // where the writing is read, so it wraps like a chat reply and keeps four lines.
    const writing = call();
    liveWords.frames = [
      { type: "delta", call: writing.id, turn: "", offset: 0, text: "First paragraph.\n\n\n\n" },
      { type: "delta", call: writing.id, turn: "", offset: 20, text: "Second   one" },
    ];
    opsVitalsCalls.mockResolvedValue(calls({ running: [writing] }));
    render(<VitalsScreen selectedTurnId={`call:${writing.id}`} onSelectTurn={vi.fn()} />);

    const box = await screen.findByLabelText(/^writing:/);
    expect(box).toHaveClass("vc-live-lines");
    expect(box.style.getPropertyValue("--vc-lines")).toBe("4");
    expect(box.textContent).toBe("First paragraph.\n\nSecond one");
  });

  it("lists the owner's calls and the debug token's for the same thing apart", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    opsVitalsCalls.mockResolvedValue(
      calls({ groups: [group({ calls: 3 }), group({ calls: 5, via: "debug token" })] }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("debug token")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(errors.mock.calls.flat().join(" ")).not.toMatch(/same key/);
    errors.mockRestore();
  });

  it("shows no live line while a call is still reading its prompt", async () => {
    opsVitalsCalls.mockResolvedValue(
      calls({ running: [call({ live_text: "stale words", first_token_ms: null })] }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("reading the prompt…")).toBeInTheDocument();
    expect(screen.queryByText("stale words")).not.toBeInTheDocument();
  });

  it("names an undescribed call by its caller rather than leaving it blank", async () => {
    opsVitalsCalls.mockResolvedValue(
      calls({
        groups: [group({ kind: "", running: 1 })],
        running: [call({ kind: "", purpose: "" })],
      }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect((await screen.findAllByText("Dave thinking")).length).toBeGreaterThan(0);
  });

  it("opens a turn's peek: what it was asked, each call's thinking and tools, the answer", async () => {
    // The owner's pick A of docs/mocks/vitals-turns/ (2026-12-22).
    const bare = { kind: "Chat", subject: "Drive time", caller: "assistant", who: "" };
    const first = call({ ...bare, task: "agent.turn", status: "ok", ended_ms: Date.now() });
    const last = call({ ...bare, task: "agent.turn", status: "ok", ended_ms: Date.now() });
    opsVitalsCalls.mockResolvedValue(
      calls({ groups: [group({ ...bare, card: "turn:r1", turn: "r1", calls: 2 })] }),
    );
    opsVitalsTurn.mockResolvedValue({
      turn: "r1",
      running: false,
      activity: "chat",
      kind: "Chat",
      subject: "Drive time",
      ref: "chat:s1",
      via: "",
      label: "assistant turn",
      asked: "How long to Rockledge at 5pm?",
      rounds: [
        {
          reasoning: "Rush hour, so live traffic.",
          text: "",
          tools: [
            {
              id: "t1",
              name: "route_time",
              arg: "Rockledge",
              result: "24 min",
              ok: true,
              ms: 1200,
            },
          ],
        },
      ],
      answer: { reasoning: "", text: "About **21 minutes** via I-95." },
      writing: null,
      source: "saved",
      calls: [first, last],
      frames: null,
    });
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: /Chat/ }));

    expect(opsVitalsTurn).toHaveBeenCalledWith("r1");
    expect(await screen.findByText("How long to Rockledge at 5pm?")).toBeInTheDocument();
    expect(screen.getByText("Rush hour, so live traffic.")).toBeInTheDocument();
    expect(screen.getByText("route_time")).toBeInTheDocument();
    expect(screen.getByText("24 min")).toBeInTheDocument();
    // Formatted as the chat formats it, not shown as raw Markdown.
    expect(screen.getByText("21 minutes").tagName).toBe("STRONG");
    expect(screen.getAllByText(/^call [12] ·/)).toHaveLength(2);
  });

  it("follows a running turn on its own stream instead of re-reading it", async () => {
    // The owner, 2026-12-23: the opened card "is kind of blocky and kind of stepping on itself".
    const bare = { kind: "Chat", subject: "Drive time", caller: "assistant", who: "" };
    opsVitalsCalls.mockResolvedValue(
      calls({ groups: [group({ ...bare, card: "turn:r1", turn: "r1", calls: 1 })] }),
    );
    opsVitalsTurn.mockClear();
    opsVitalsTurn.mockResolvedValue({
      turn: "r1",
      running: true,
      activity: "chat",
      kind: "Chat",
      subject: "Drive time",
      ref: "chat:s1",
      via: "",
      label: "assistant turn",
      asked: "How long to Rockledge?",
      rounds: [{ reasoning: "Rush hour", text: "", tools: [] }],
      answer: null,
      writing: "Rush hour",
      source: "live",
      calls: [call({ ...bare, task: "agent.turn" })],
      frames: 7,
    });
    let finish: () => void = () => {};
    const ended = new Promise<void>((resolve) => {
      finish = resolve;
    });
    chatResume.mockImplementation(async function* () {
      yield { type: "reasoning_delta", text: ", so live traffic." };
      yield { type: "tool_call", id: "t1", name: "route_time", arguments: { to: "Rockledge" } };
      yield { type: "tool_result", tool_call_id: "t1", ok: true, summary: "24 min" };
      yield { type: "text_delta", text: "About 21 " };
      yield { type: "text_delta", text: "minutes." };
      await ended;
    });
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: /Chat/ }));

    expect(await screen.findByText("About 21 minutes.")).toBeInTheDocument();
    expect(chatResume).toHaveBeenCalledWith("r1", 7, expect.any(AbortSignal));
    expect(screen.getByText("Rush hour, so live traffic.")).toBeInTheDocument();
    expect(screen.getByText("24 min")).toBeInTheDocument();
    // The words are in their round once, not again under a "writing now" line.
    expect(screen.queryByText("writing now")).not.toBeInTheDocument();
    expect(opsVitalsTurn).toHaveBeenCalledTimes(1);
    finish();
  });

  it("keeps lone calls apart, folding a long run of alike ones under the first", async () => {
    // The report: 59 unrelated debug calls read as one "assistant turn" (owner, 2026-12-22).
    const lone = (n: number) =>
      group({
        kind: "",
        subject: "",
        caller: "assistant",
        who: "",
        label: "assistant turn",
        via: "debug token",
        card: `call:c${n}`,
        calls: 1,
        preview: `case ${n}`,
        last_ms: Date.now() - n * 1000,
      });
    opsVitalsCalls.mockResolvedValue(calls({ groups: [1, 2, 3, 4].map(lone) }));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("case 1")).toBeInTheDocument();
    expect(screen.queryByText("case 2")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /3 more like this/ }));
    expect(screen.getByText("case 4")).toBeInTheDocument();
  });

  it("lists each call on request, with why one failed", async () => {
    opsVitalsCalls.mockResolvedValue(
      calls({
        groups: [group({ activity: "coder", kind: "Coder", subject: "JBrain2", calls: 1 })],
        calls: [
          call({
            activity: "coder",
            kind: "Coder",
            subject: "JBrain2",
            status: "failed",
            error: "gateway HTTP 500",
            ended_ms: Date.now(),
          }),
        ],
      }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    fireEvent.click(await screen.findByRole("tab", { name: /Calls/ }));

    expect(screen.getByText(/gateway HTTP 500/)).toBeInTheDocument();
  });

  it("opens a group's calls indented under it, as its own children", async () => {
    opsVitalsCalls.mockResolvedValue(
      calls({
        groups: [group({ activity: "coder", kind: "Coder", subject: "JBrain2", calls: 1 })],
        calls: [
          call({
            activity: "coder",
            kind: "Coder",
            subject: "JBrain2",
            error: "gateway HTTP 500",
            status: "failed",
            ended_ms: Date.now(),
          }),
        ],
      }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    const row = await screen.findByRole("button", { name: /1 call/ });
    expect(screen.queryByRole("region", { name: /calls$/ })).not.toBeInTheDocument();
    fireEvent.click(row);

    expect(row).toHaveAttribute("aria-expanded", "true");
    const children = screen.getByRole("region", { name: /calls$/ });
    expect(children).toHaveClass("vc-children");
    expect(within(children).getByText(/gateway HTTP 500/)).toBeInTheDocument();
  });

  it("opens one call as its own level", async () => {
    const onSelectTurn = vi.fn();
    const running = gm();
    opsVitalsCalls.mockResolvedValue(
      calls({ groups: [group({ running: 1 })], running: [running] }),
    );
    const { rerender } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={onSelectTurn} />);

    fireEvent.click(await screen.findByText("Narrating turn 14 of The Sunken Keep"));
    expect(onSelectTurn).toHaveBeenCalledWith(`call:${running.id}`);
    rerender(<VitalsScreen selectedTurnId={`call:${running.id}`} onSelectTurn={onSelectTurn} />);

    expect(await screen.findByText("Prefill speed")).toBeInTheDocument();
    expect(screen.getByText("Decode speed")).toBeInTheDocument();
    expect(screen.getByText("Written so far")).toBeInTheDocument();
    expect(screen.getByText("Where the time went")).toBeInTheDocument();
  });

  it("asks for the whole range, past 15 minutes", async () => {
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsVitalsCalls).toHaveBeenCalledWith(900));

    fireEvent.click(screen.getByRole("button", { name: "7d" }));

    await waitFor(() => expect(opsVitalsCalls).toHaveBeenCalledWith(7 * 86_400));
    // The graph reads a week to now in two-hour columns (the column holding now included),
    // and from the box's history, not the browser's hour-long ring.
    const week = ([seconds, n, until]: unknown[]) =>
      seconds === 85 * 7200 && n === 85 && until === null;
    await waitFor(() => expect(opsVitalsAttribution.mock.calls.some(week)).toBe(true));
    await waitFor(() => expect(opsVitalsRangeHistory.mock.calls.some(week)).toBe(true));
  });

  it("reads the columns of a window dragged into the past, ending where it was left", async () => {
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    await waitFor(() => expect(opsVitalsAttribution).toHaveBeenCalled());
    const plot = screen.getByRole("img", { name: /GPU busy/ }).parentElement as HTMLElement;
    plot.getBoundingClientRect = () => ({ left: 0, width: 300 }) as DOMRect;

    // Two widths to the right: the window ends half an hour ago.
    fireEvent.pointerDown(plot, { pointerId: 1, clientX: 0, pointerType: "touch" });
    fireEvent.pointerMove(plot, { pointerId: 1, clientX: 600, pointerType: "touch" });
    fireEvent.pointerUp(plot, { pointerId: 1, clientX: 600, pointerType: "touch" });

    await waitFor(() =>
      expect(opsVitalsAttribution.mock.calls.some(([, , until]) => typeof until === "number")).toBe(
        true,
      ),
    );
    expect(screen.getByRole("button", { name: "Back to now" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "15m" })).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(screen.getByRole("button", { name: "Back to now" }));
    expect(screen.queryByRole("button", { name: "Back to now" })).toBeNull();
  });

  it("splits the legend by each feature's share of model time", async () => {
    opsVitalsCalls.mockResolvedValue(
      calls({
        activities: [
          { activity: "games", calls: 10, busy_ms: 750_000, output_tokens: 1, cloud: 0 },
          { activity: "coder", calls: 2, busy_ms: 250_000, output_tokens: 1, cloud: 0 },
        ],
      }),
    );
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("75%")).toBeInTheDocument();
    expect(screen.getByText("25%")).toBeInTheDocument();
  });

  it("says a quiet window had no calls", async () => {
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("No model calls in the last 15m.")).toBeInTheDocument();
  });
});

describe("the speed lines on the graph", () => {
  const qwen = (points: CallSpeed["models"][number]["points"]): CallSpeed => ({
    start_ms: Date.now() - 900_000,
    grid_start_ms: Date.now() - 900_000,
    step_ms: 10_000,
    models: [
      {
        model: "grok-4.3",
        local: false,
        calls: 400,
        prefill_tps: null,
        decode_tps: 96,
        ttft_ms: 900,
        cache_reuse: null,
        input_tokens: 1,
        output_tokens: 1,
        points: [
          {
            at_ms: Date.now() - 60_000,
            first_token_ms: null,
            end_ms: Date.now() - 50_000,
            prefill_tps: null,
            decode_tps: 96,
          },
        ],
      },
      {
        model: "qwen3-vl-30b",
        local: true,
        calls: 120,
        prefill_tps: 420,
        decode_tps: 38,
        ttft_ms: 1300,
        cache_reuse: 0.91,
        input_tokens: 1_000_000,
        output_tokens: 50_000,
        points,
      },
    ],
    slowest: [gm()],
  });

  beforeEach(() => {
    const now = Date.now();
    history.samples = Array.from({ length: 300 }, (_, i) => ({
      at: now - (300 - i) * 1000,
      gpu: 90,
    }));
    opsTurns.mockReset().mockResolvedValue(roster([]));
    opsVitalsCalls.mockReset().mockImplementation(noCalls);
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    opsVitalsSpeed.mockReset().mockResolvedValue(null);
  });

  it("are read with the range, with no tab to open first", async () => {
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await waitFor(() => expect(opsVitalsSpeed).toHaveBeenCalledWith(900, 90));
    expect(screen.queryByRole("button", { name: "Speed" })).toBeNull();
  });

  it("draws the busiest on-box model's prefill and decode over dimmed bars, with chips", async () => {
    const now = Date.now();
    opsVitalsSpeed.mockResolvedValue(
      qwen([
        {
          at_ms: now - 200_000,
          first_token_ms: null,
          end_ms: now - 190_000,
          prefill_tps: 400,
          decode_tps: 37,
        },
        {
          at_ms: now - 100_000,
          first_token_ms: null,
          end_ms: now - 90_000,
          prefill_tps: null,
          decode_tps: 39,
        },
      ]),
    );
    const { container } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText("qwen3-vl-30b")).toBeInTheDocument();
    const plot = container.querySelector(".stacked-plot");
    expect(plot).toHaveClass("with-lines");
    // The cloud model is busier but holds no GPU: its 96 t/s is nowhere on the graph.
    expect(container.querySelector(".plot-chip.speed-decode")).toHaveTextContent("39");
    expect(container.querySelector(".plot-chip.speed-prefill")).toHaveTextContent("400");
    // The model's medians, in one row under the graph.
    const row = container.querySelector(".vitals-speed-row");
    expect(row).toHaveTextContent("Decode38 t/s");
    expect(row).toHaveTextContent("Prefill420 t/s");
    expect(row).toHaveTextContent("From cache91%");
    expect(row).toHaveTextContent("First word1s");
  });

  it("leads the decode chip with a running call's live speed, drawn dashed", async () => {
    const now = Date.now();
    opsVitalsSpeed.mockResolvedValue(
      qwen([
        {
          at_ms: now - 200_000,
          first_token_ms: null,
          end_ms: now - 190_000,
          prefill_tps: 400,
          decode_tps: 37,
        },
      ]),
    );
    opsVitalsCalls.mockResolvedValue(
      calls({ running: [call({ started_ms: now - 20_000, prefill_tps: 510, decode_tps: 24 })] }),
    );
    const { container } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await waitFor(() =>
      expect(container.querySelector(".plot-chip.speed-decode")).toHaveTextContent("24"),
    );
    expect(container.querySelector(".speed-decode path.live")?.getAttribute("d")).not.toBe("");
  });

  it("draws no lines and no row when no on-box model has a speed", async () => {
    const { container } = render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    await waitFor(() => expect(opsVitalsSpeed).toHaveBeenCalled());
    expect(container.querySelector(".stacked-plot")).not.toHaveClass("with-lines");
    expect(container.querySelector(".vitals-speed-row")).toBeNull();
  });

  it("folds the range's slowest calls into the calls list", async () => {
    opsVitalsSpeed.mockResolvedValue(qwen([]));
    opsVitalsCalls.mockResolvedValue(calls({ groups: [group()] }));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    fireEvent.click(await screen.findByRole("tab", { name: /Slowest/ }));

    expect(screen.getByText("Campaign GM")).toBeInTheDocument();
  });

  it("moves along the tab row with the arrow keys, one stop in the tab order", async () => {
    opsVitalsSpeed.mockResolvedValue(qwen([]));
    opsVitalsCalls.mockResolvedValue(calls({ groups: [group()] }));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);

    const turns = await screen.findByRole("tab", { name: /Turns/ });
    expect(turns).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: /Calls/ })).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(turns, { key: "ArrowLeft" });

    const slowest = screen.getByRole("tab", { name: /Slowest/ });
    expect(slowest).toHaveAttribute("aria-selected", "true");
    expect(slowest).toHaveFocus();
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", slowest.id);
  });
});

describe("formatChip", () => {
  it("fits a chip at any speed", () => {
    expect(formatChip(38.4)).toBe("38");
    expect(formatChip(999.7)).toBe("1.0k");
    expect(formatChip(1540)).toBe("1.5k");
    expect(formatChip(12_400)).toBe("12k");
  });
});

describe("prefillColumns", () => {
  it("averages the meter per column over the seconds it was reading, on the box's clock", () => {
    const now = Date.now();
    // The phone runs 2 s ahead of the box.
    const at = (boxMs: number) => ({ at: boxMs + 2000, gpu: 90 });
    const samples = [
      { ...at(now - 25_000), prefill: 400 },
      { ...at(now - 24_000), prefill: 600 },
      { ...at(now - 23_000), prefill: null },
      { ...at(now - 2000), prefill: 300 },
    ];
    // The 600 reading offered twice by a reconnect counts once.
    const cols = prefillColumns(
      [...samples.slice(0, 2), samples[1] as (typeof samples)[number], ...samples.slice(2)],
      now - 30_000,
      10_000,
      3,
      2000,
      now,
    );
    expect(cols.values).toEqual([500, null, 300]);
    expect(cols.now).toBe(300);
  });

  it("is not reading now once the newest second is old or idle", () => {
    const now = Date.now();
    const cols = prefillColumns(
      [{ at: now - 10_000, gpu: 90, prefill: 300 }],
      now - 30_000,
      10_000,
      3,
      0,
      now,
    );
    expect(cols.now).toBeNull();
  });

  it("draws a read still going in the newest column, though its last second fell before", () => {
    const now = 1_800_000_030_500;
    const cols = prefillColumns(
      [{ at: now - 1000, gpu: 90, prefill: 450 }],
      1_800_000_000_000,
      10_000,
      4,
      0,
      now,
    );
    expect(cols.values).toEqual([null, null, 450, 450]);
    expect(cols.now).toBe(450);
  });
});

describe("decodeColumns", () => {
  it("reads the box's decode meter per column, and the calls' output where it has none", () => {
    const now = 1_800_000_030_500;
    const start = 1_800_000_000_000;
    const cols = decodeColumns(
      [
        // Another model's background job writing beside it is not this line's.
        { at: start + 21_000, gpu: 90, decode: { qwen: 20, small: 90 } },
        { at: start + 22_000, gpu: 90, decode: { qwen: 24 } },
        { at: now - 500, gpu: 90, decode: { qwen: 30 } },
      ],
      "qwen",
      start,
      10_000,
      4,
      0,
      now,
      // The calls' grid starts a column later; its first column fills the meter's second.
      { startMs: start + 10_000, stepMs: 10_000, values: [18, 99, null] },
    );
    // A long answer with nothing finished in the window still draws, from the meter.
    expect(cols.values).toEqual([null, 18, 22, 30]);
    expect(cols.now).toBe(30);
  });

  it("ignores the calls' columns when they were cut for another range", () => {
    const now = 1_800_000_030_500;
    const start = 1_800_000_000_000;
    const cols = decodeColumns([], "qwen", start, 10_000, 2, 0, now, {
      startMs: start,
      stepMs: 60_000,
      values: [40, 40],
    });
    expect(cols.values).toEqual([null, null]);
    expect(cols.now).toBeNull();
  });

  it("with no model to follow, counts only a second one model wrote", () => {
    const start = 1_800_000_000_000;
    const cols = decodeColumns(
      [
        { at: start + 1000, gpu: 90, decode: { a: 20, b: 40 } },
        { at: start + 11_000, gpu: 90, decode: { a: 25 } },
      ],
      null,
      start,
      10_000,
      2,
      0,
      start + 60_000,
      null,
    );
    expect(cols.values).toEqual([null, 25]);
  });
});

describe("withFreshCalls", () => {
  const p = (at: number) => ({
    at_ms: at,
    first_token_ms: null,
    end_ms: at + 5,
    prefill_tps: 400,
    decode_tps: 40,
  });

  const done = (over: Partial<ModelCall>): ModelCall =>
    call({ model: "m", status: "ok", output_tokens: 400, decode_tps: 30, ...over });

  it("adds the lead model's calls that finished since the speed read, and nothing older", () => {
    const listed = [
      done({ id: "a", started_ms: 200, ended_ms: 210 }),
      done({ id: "b", started_ms: 50, ended_ms: 60 }),
      done({ id: "c", model: "other", started_ms: 300, ended_ms: 310 }),
      done({ id: "d", started_ms: 400, ended_ms: null }),
    ];
    const merged = withFreshCalls([p(100)], listed, "m");
    expect(merged.map((x) => x.at_ms)).toEqual([100, 200]);
    expect(merged[1]).toMatchObject({ end_ms: 210, decode_tps: 30, prefill_tps: null });
  });

  it("holds a call to the speed read's own bar, so it never flickers in for one poll", () => {
    const listed = [
      done({ id: "failed", started_ms: 200, ended_ms: 210, status: "error" }),
      done({ id: "tiny", started_ms: 300, ended_ms: 310, output_tokens: 5 }),
      done({
        id: "cached",
        started_ms: 400,
        ended_ms: 410,
        output_tokens: 5,
        input_tokens: 5000,
        cached_tokens: 4990,
        prefill_tps: 900,
      }),
    ];
    expect(withFreshCalls([p(100)], listed, "m")).toEqual([p(100)]);
  });
});

describe("buildColumns", () => {
  const range = { seconds: 600, buckets: 2, live: false };
  // A whole step, so the grid's current column is [at, at + 5m) and the one before it full.
  const at = 1_800_000_000_000;
  const busy = (games: number, coder: number, chat = 0) => ({
    start_ms: at - 300_000,
    step_ms: 300_000,
    busy_s: { chat: [chat, 0], games: [games, 0], coder: [coder, 0], jobs: [0, 0] },
  });
  const wide = (gpu: number, gpu_max: number | null = null) => ({
    step_seconds: 30,
    samples: [{ at_ms: at - 200_000, gpu, gpu_max }],
  });

  it("gives an image render and a music render their own colors", () => {
    const grid = {
      start_ms: at - 300_000,
      step_ms: 300_000,
      busy_s: { chat: [0, 0], images: [100, 0], music: [200, 0] },
    };
    const { columns } = buildColumns(range, [], wide(90), grid, at + 1);
    // A render is no model call, but the box's render record splits it out of the gray
    // (lanes in ACTIVITIES order: chat, jobs, images, music, games, coder).
    expect(columns[0]?.parts).toEqual([0, 0, 30, 60, 0, 0]);
  });

  it("colors the GPU reading by the share of time each feature held a model", () => {
    const { columns } = buildColumns(range, [], wide(80, 95), busy(225, 75), at + 1);
    const [first, second] = columns;
    // Held for the whole bucket: all 80% is colored, 3:1 games to coder.
    expect(first?.parts).toEqual([0, 0, 0, 0, 60, 20]);
    expect(first?.peak).toBe(95);
    expect(second?.gpu).toBeNull();
  });

  it("leaves GPU work no call explains uncolored", () => {
    const { columns } = buildColumns(range, [], wide(80), busy(0, 0, 30), at + 1);
    // A model held for a tenth of the bucket colors a tenth of the reading; the rest was a
    // load or a render, and is not blamed on chat.
    expect(columns[0]?.parts[0]).toBeCloseTo(8);
  });

  it("keeps a sample in its column from one poll to the next", () => {
    // The attribution read is stamped to the millisecond; the grid must not move with it.
    const a = buildColumns(range, [], wide(80), busy(300, 0), at + 1000);
    const b = buildColumns(
      range,
      [],
      wide(80),
      { ...busy(300, 0), start_ms: at - 300_000 + 1700 },
      at + 2700,
    );
    expect(a.startMs).toBe(b.startMs);
    expect(b.columns[0]?.parts[4]).toBe(80);
  });

  it("colors the column holding now against the time it has lived, not a whole step", () => {
    // Two minutes into a five-minute column, held throughout: all of it is colored.
    const now = at + 120_000;
    const current = {
      start_ms: at - 300_000,
      step_ms: 300_000,
      busy_s: {
        chat: [0, 0],
        games: [0, 120],
        coder: [0, 0],
        jobs: [0, 0],
      },
    };
    const { columns } = buildColumns(
      range,
      [],
      { step_seconds: 30, samples: [{ at_ms: at + 60_000, gpu: 90, gpu_max: null }] },
      current,
      now,
    );
    expect(columns[1]?.parts[4]).toBe(90);
  });

  it("ends the grid at the column holding now, on whole steps", () => {
    expect(columnGrid({ seconds: 600, buckets: 2 }, at + 1)).toEqual({
      startMs: at - 300_000,
      stepMs: 300_000,
      endMs: at + 300_000,
    });
  });

  it("does not draw another range's attribution onto this one's grid", () => {
    const stale = { ...busy(300, 0), step_ms: 10_000 };
    const { columns } = buildColumns(range, [], wide(80), stale, at + 1);
    expect(columns[0]?.parts).toEqual([0, 0, 0, 0, 0, 0]);
  });

  it("places the ring's samples on the box's clock", () => {
    // The phone runs 20s ahead of the box; a reading stamped "now" on the phone is the box's
    // now, in the current column, not 20 seconds into the future.
    const live = { seconds: 60, buckets: 6, live: true };
    const phoneNow = at + 5000 + 20_000;
    const { columns } = buildColumns(
      live,
      [{ at: phoneNow - 100, gpu: 70 }],
      null,
      null,
      phoneNow,
      20_000,
    );
    expect(columns.at(-1)?.gpu).toBe(70);
  });
});

describe("switching range", () => {
  beforeEach(() => {
    opsTurns.mockReset().mockResolvedValue(roster([]));
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    opsVitalsCalls.mockReset().mockImplementation(noCalls);
  });

  it("never shows the last range's calls under the new range's label", async () => {
    opsVitalsCalls.mockResolvedValue(calls({ groups: [group({ kind: "Campaign GM", calls: 7 })] }));
    render(<VitalsScreen selectedTurnId={null} onSelectTurn={vi.fn()} />);
    expect(await screen.findByText("Model calls, last 15m")).toBeInTheDocument();

    opsVitalsCalls.mockImplementation(() => new Promise<ModelCalls>(() => {}));
    fireEvent.click(screen.getByRole("button", { name: "7d" }));

    expect(await screen.findByText("reading the model calls…")).toBeInTheDocument();
    expect(screen.queryByText("Campaign GM")).not.toBeInTheDocument();
  });
});

describe("a turn opened from a call", () => {
  it("climbs back to the call, not to level 1", async () => {
    const started = Date.parse("2026-08-16T07:42:00Z");
    const chat = call({
      kind: "Chat",
      ref: "chat:sess_4b1e",
      started_ms: started,
      activity: "chat",
    });
    opsVitalsCalls.mockReset().mockResolvedValue(calls({ running: [chat] }));
    opsTurns.mockReset().mockResolvedValue(
      roster([
        turn({
          id: "run_old",
          started_at: "2026-08-16T07:30:00Z",
          ended_at: "2026-08-16T07:31:00Z",
        }),
        turn({ id: "run_parent" }),
      ]),
    );
    opsTurnDetail.mockReset().mockResolvedValue({ steps: [], output: null, prompt: null });
    const onSelectTurn = vi.fn();
    const { rerender } = render(
      <VitalsScreen selectedTurnId={`call:${chat.id}`} onSelectTurn={onSelectTurn} />,
    );

    fireEvent.click(await screen.findByRole("button", { name: /Turn details/ }));
    // The turn running when the call started, not the chat's earlier one.
    expect(onSelectTurn).toHaveBeenLastCalledWith(`call:${chat.id}|run_parent`);

    rerender(
      <VitalsScreen selectedTurnId={`call:${chat.id}|run_parent`} onSelectTurn={onSelectTurn} />,
    );
    const backs = await screen.findAllByRole("button", { name: "Back" });
    fireEvent.click(backs.at(-1) as HTMLElement);
    expect(onSelectTurn).toHaveBeenLastCalledWith(`call:${chat.id}`);
  });
});

describe("a call's speed graph", () => {
  beforeEach(() => {
    opsTurns.mockReset().mockResolvedValue(roster([]));
    opsVitalsEvents.mockReset().mockResolvedValue([]);
    opsVitalsCallTrace.mockReset();
  });

  it("draws decode speed across the call with the prefill stretch shaded", async () => {
    const started = Date.now() - 20_000;
    const done = call({
      status: "ok",
      started_ms: started,
      first_token_ms: started + 4000,
      ended_ms: started + 10_000,
      prefill_tps: 900,
      decode_tps: 40,
    });
    opsVitalsCalls.mockReset().mockResolvedValue(calls({ calls: [done] }));
    opsVitalsCallTrace.mockResolvedValue({
      started_ms: started,
      first_token_ms: started + 4000,
      ended_ms: started + 10_000,
      prompt_ms: null,
      input_tokens: 9000,
      cached_tokens: 1000,
      points: [
        [6000, 80],
        [8000, 120],
        [10000, 240],
      ],
    });
    render(<VitalsScreen selectedTurnId={`call:${done.id}`} onSelectTurn={vi.fn()} />);

    const graph = await screen.findByRole("img", { name: "Decode speed over the call" });
    expect(opsVitalsCallTrace).toHaveBeenCalledWith(done.id);
    // 40, then 20, then 60 tokens a second: one stepped line, never broken apart.
    const d = graph.querySelector(".ln")?.getAttribute("d") ?? "";
    const m = /^M40,([\d.]+)H60V([\d.]+)H80V([\d.]+)H100$/.exec(d);
    expect(m).not.toBeNull();
    const [y40, y20, y60] = (m ?? []).slice(1).map(Number);
    // Higher speed sits higher on the chart (smaller y).
    expect(y60).toBeLessThan(y40 as number);
    expect(y40).toBeLessThan(y20 as number);
    expect(graph.querySelector(".prefill")?.getAttribute("width")).toBe("40");
    expect(screen.getByText("prefill 4s · 900 t/s avg")).toBeInTheDocument();
    expect(screen.getByText("top 60 t/s")).toBeInTheDocument();
  });

  it("says a running call is still reading rather than drawing nothing", async () => {
    const reading = call({ started_ms: Date.now() - 3000 });
    opsVitalsCalls.mockReset().mockResolvedValue(calls({ running: [reading] }));
    opsVitalsCallTrace.mockResolvedValue({
      started_ms: reading.started_ms,
      first_token_ms: null,
      ended_ms: null,
      prompt_ms: null,
      input_tokens: null,
      cached_tokens: null,
      points: [],
    });
    render(<VitalsScreen selectedTurnId={`call:${reading.id}`} onSelectTurn={vi.fn()} />);

    expect(await screen.findByText(/Still reading the prompt/)).toBeInTheDocument();
  });
});
